// Shared letterbox-accurate Stage bounding-box visual feedback overlay and pure box model helpers.
// Mirrors h3_continuity/visual_boxes.py validation, interpolation, occlusion hold-forward, and rebasing 1:1.
import { setText } from './h3c_dom.mjs?v=59dbfd6fe908';
import { icon } from './h3c_icons.mjs?v=e91c97b6efd3';

export const MAX_VISUAL_BOXES = 8;
export const MAX_BOX_NOTE_CHARS = 200;
export const MIN_BOX_SIZE = 0.01;
export const VISUAL_BOX_INTENTS = Object.freeze(['change', 'keep']);

const BBOX_UPPER_TOLERANCE = 1e-4;
const NUDGE_STEP = 0.005;
const STYLE_ID = 'h3c-stage-annotations-style';
const HANDLES = ['nw', 'n', 'ne', 'e', 'se', 's', 'sw', 'w'];
const HANDLE_LABELS = {
  nw: 'Resize top-left corner',
  n: 'Resize top edge',
  ne: 'Resize top-right corner',
  e: 'Resize right edge',
  se: 'Resize bottom-right corner',
  s: 'Resize bottom edge',
  sw: 'Resize bottom-left corner',
  w: 'Resize left edge',
};

const OVERLAY_CSS = `
.h3csa-overlay {
  position: absolute;
  inset: 0;
  z-index: 8;
  pointer-events: none;
  user-select: none;
  font-family: inherit;
}
.h3csa-toolbar-wrap {
  position: absolute;
  top: 8px;
  left: 8px;
  right: 8px;
  z-index: 3;
  display: flex;
  justify-content: center;
  pointer-events: none;
}
.h3csa-toolbar {
  pointer-events: auto;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  max-width: 100%;
  padding: 6px 8px;
  border-radius: 8px;
  background: rgba(16, 20, 28, 0.92);
  border: 1px solid rgba(148, 163, 184, 0.28);
  box-shadow: 0 4px 16px rgba(0, 0, 0, 0.45);
  color: #e5ecf6;
  font-size: 12px;
}
.h3csa-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-height: 26px;
  padding: 3px 8px;
  border-radius: 5px;
  border: 1px solid rgba(148, 163, 184, 0.3);
  background: rgba(30, 37, 50, 0.92);
  color: #e5ecf6;
  font-size: 11px;
  line-height: 1.2;
  cursor: pointer;
}
.h3csa-btn:hover:not(:disabled) {
  background: rgba(45, 56, 74, 0.96);
  border-color: rgba(148, 163, 184, 0.55);
}
.h3csa-btn:disabled {
  opacity: 0.45;
  cursor: default;
}
.h3csa-btn svg { width: 13px; height: 13px; flex: 0 0 auto; }
.h3csa-btn[data-sa-intent="change"][aria-pressed="true"] {
  background: rgba(255, 59, 48, 0.25);
  border-color: #FF3B30;
  color: #ffd6d3;
}
.h3csa-btn[data-sa-intent="keep"][aria-pressed="true"] {
  background: rgba(34, 197, 94, 0.25);
  border-color: #22C55E;
  color: #d1fae5;
}
.h3csa-btn-primary {
  background: #2563eb;
  border-color: #3b82f6;
  color: #fff;
}
.h3csa-btn-primary:hover:not(:disabled) {
  background: #1d4ed8;
  border-color: #60a5fa;
}
.h3csa-dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 999px;
}
.h3csa-dot-change { background: #FF3B30; }
.h3csa-dot-keep { background: #22C55E; }
.h3csa-note {
  min-width: 140px;
  width: 190px;
  max-width: 260px;
  min-height: 26px;
  padding: 3px 8px;
  border-radius: 5px;
  border: 1px solid rgba(148, 163, 184, 0.35);
  background: rgba(12, 16, 23, 0.94);
  color: #f1f5f9;
  font-size: 11px;
}
.h3csa-note:disabled { opacity: 0.45; }
.h3csa-sep {
  width: 1px;
  height: 18px;
  background: rgba(148, 163, 184, 0.25);
}
.h3csa-surface {
  position: absolute;
  z-index: 1;
  pointer-events: auto;
  cursor: crosshair;
  touch-action: none;
  overflow: visible;
}
.h3csa-surface.h3csa-readonly {
  cursor: default;
}
.h3csa-box {
  position: absolute;
  box-sizing: border-box;
  border: 2px solid var(--h3csa-color, #FF3B30);
  background: var(--h3csa-fill, rgba(255, 59, 48, 0.12));
  cursor: move;
  pointer-events: auto;
  outline: none;
}
.h3csa-box.h3csa-intent-keep {
  --h3csa-color: #22C55E;
  --h3csa-fill: rgba(34, 197, 94, 0.12);
}
.h3csa-box.h3csa-intent-change {
  --h3csa-color: #FF3B30;
  --h3csa-fill: rgba(255, 59, 48, 0.12);
}
.h3csa-box.h3csa-selected {
  box-shadow: 0 0 0 1px rgba(255, 255, 255, 0.85), 0 0 10px rgba(0, 0, 0, 0.45);
  z-index: 2;
}
.h3csa-box.h3csa-box-ghost {
  border-style: dashed;
  opacity: 0.55;
  background: transparent;
}
.h3csa-badge {
  position: absolute;
  left: -2px;
  top: -22px;
  max-width: 240px;
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--h3csa-color, #FF3B30);
  color: #fff;
  font-size: 11px;
  font-weight: 700;
  line-height: 16px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  pointer-events: none;
}
.h3csa-box[data-badge-inside="true"] .h3csa-badge {
  top: 2px;
  left: 2px;
}
.h3csa-kf-dot {
  position: absolute;
  right: 4px;
  top: 4px;
  width: 8px;
  height: 8px;
  background: #fff;
  border: 1.5px solid var(--h3csa-color, #FF3B30);
  transform: rotate(45deg);
  pointer-events: none;
}
.h3csa-handle {
  position: absolute;
  width: 10px;
  height: 10px;
  margin-left: -5px;
  margin-top: -5px;
  border-radius: 2px;
  background: #fff;
  border: 1.5px solid var(--h3csa-color, #FF3B30);
  box-sizing: border-box;
  pointer-events: auto;
}
.h3csa-handle[data-handle="nw"] { left: 0%; top: 0%; cursor: nwse-resize; }
.h3csa-handle[data-handle="n"]  { left: 50%; top: 0%; cursor: ns-resize; }
.h3csa-handle[data-handle="ne"] { left: 100%; top: 0%; cursor: nesw-resize; }
.h3csa-handle[data-handle="e"]  { left: 100%; top: 50%; cursor: ew-resize; }
.h3csa-handle[data-handle="se"] { left: 100%; top: 100%; cursor: nwse-resize; }
.h3csa-handle[data-handle="s"]  { left: 50%; top: 100%; cursor: ns-resize; }
.h3csa-handle[data-handle="sw"] { left: 0%; top: 100%; cursor: nesw-resize; }
.h3csa-handle[data-handle="w"]  { left: 0%; top: 50%; cursor: ew-resize; }
.h3csa-draft {
  position: absolute;
  box-sizing: border-box;
  border: 2px dashed var(--h3csa-color, #FF3B30);
  background: var(--h3csa-fill, rgba(255, 59, 48, 0.14));
  pointer-events: none;
  z-index: 3;
}
.h3csa-draft.h3csa-intent-keep {
  --h3csa-color: #22C55E;
  --h3csa-fill: rgba(34, 197, 94, 0.14);
}
`;

function ensureOverlayStyle() {
  if (typeof document === 'undefined' || !document.head || document.getElementById?.(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = OVERLAY_CSS;
  document.head.append(style);
}

function isRecord(value) {
  return value != null && typeof value === 'object' && !Array.isArray(value);
}

function isFiniteNumber(value) {
  return typeof value === 'number' && Number.isFinite(value);
}

function isInt(value) {
  return typeof value === 'number' && Number.isInteger(value);
}

function copyBbox(kf) {
  const bbox = kf?.bbox;
  if (Array.isArray(bbox) && bbox.length === 4 && bbox.every(isFiniteNumber)) {
    return [bbox[0], bbox[1], bbox[2], bbox[3]];
  }
  return null;
}

function clampBbox(rawBbox) {
  if (!Array.isArray(rawBbox) || rawBbox.length !== 4) return null;
  let [x, y, w, h] = rawBbox.map(Number);
  if (![x, y, w, h].every(Number.isFinite)) return null;
  w = Math.max(MIN_BOX_SIZE, Math.min(1, w));
  h = Math.max(MIN_BOX_SIZE, Math.min(1, h));
  x = Math.max(0, Math.min(1 - w, x));
  y = Math.max(0, Math.min(1 - h, y));
  return [x, y, w, h];
}

function validateBbox(rawBbox, { strict = false, label = 'bbox' } = {}) {
  if (!Array.isArray(rawBbox) || rawBbox.length !== 4) {
    if (strict) throw new Error(`${label} must be a 4-element [x, y, w, h] list`);
    return null;
  }
  if (rawBbox.some((v) => !isFiniteNumber(v))) {
    if (strict) throw new Error(`${label} coordinates must be finite numbers`);
    return null;
  }
  let [x, y, w, h] = rawBbox;
  if (x < 0 || y < 0 || x > 1 || y > 1) {
    if (strict) throw new Error(`${label} origin (x=${x}, y=${y}) must be within [0, 1]`);
    return null;
  }
  if (w < MIN_BOX_SIZE || h < MIN_BOX_SIZE) {
    if (strict) throw new Error(`${label} size (w=${w}, h=${h}) must be at least ${MIN_BOX_SIZE}`);
    return null;
  }
  if (x + w > 1 + BBOX_UPPER_TOLERANCE || y + h > 1 + BBOX_UPPER_TOLERANCE) {
    if (strict) throw new Error(`${label} extent exceeds normalized [0, 1] bounds`);
    return null;
  }
  if (x + w > 1) {
    w = Math.max(MIN_BOX_SIZE, 1 - x);
    if (x + w > 1) x = Math.max(0, Math.min(x, 1 - w));
  }
  if (y + h > 1) {
    h = Math.max(MIN_BOX_SIZE, 1 - y);
    if (y + h > 1) y = Math.max(0, Math.min(y, 1 - h));
  }
  return [x, y, w, h];
}

/**
 * Validate and normalize Stage visual feedback boxes.
 * Mirrors `h3_continuity/visual_boxes.py:validate_visual_boxes` 1:1 when `strict: true`.
 */
export function normalizeVisualBoxes(
  rawBoxes,
  { minFrame = 0, maxFrame = null, strict = false, label = 'visual_boxes' } = {},
) {
  if (rawBoxes == null) return [];
  if (!Array.isArray(rawBoxes)) {
    if (strict) throw new Error(`${label} must be a list`);
    return [];
  }
  if (!isInt(minFrame) || minFrame < 0) {
    if (strict) throw new Error(`${label} minFrame must be a nonnegative integer`);
    minFrame = 0;
  }
  if (maxFrame != null && (!isInt(maxFrame) || maxFrame <= minFrame)) {
    if (strict) throw new Error(`${label} maxFrame must be an integer greater than minFrame`);
    maxFrame = null;
  }
  if (rawBoxes.length > MAX_VISUAL_BOXES) {
    if (strict) throw new Error(`${label} supports at most ${MAX_VISUAL_BOXES} boxes (got ${rawBoxes.length})`);
  }

  const normalized = [];
  const seenIds = new Set();

  for (let idx = 0; idx < rawBoxes.length; idx++) {
    if (!strict && normalized.length >= MAX_VISUAL_BOXES) break;
    const item = rawBoxes[idx];
    const itemLabel = `${label}[${idx}]`;
    if (!isRecord(item)) {
      if (strict) throw new Error(`${itemLabel} must be an object`);
      continue;
    }

    const boxId = item.id;
    if (!isInt(boxId) || boxId < 1 || boxId > MAX_VISUAL_BOXES) {
      if (strict) throw new Error(`${itemLabel}.id must be an integer from 1 to ${MAX_VISUAL_BOXES}`);
      continue;
    }
    if (seenIds.has(boxId)) {
      if (strict) throw new Error(`${label} contains duplicate box id ${boxId}`);
      continue;
    }

    const rawIntent = item.intent;
    const intent = rawIntent == null ? 'change' : rawIntent;
    if (!VISUAL_BOX_INTENTS.includes(intent)) {
      if (strict) throw new Error(`${itemLabel}.intent must be one of ${JSON.stringify(VISUAL_BOX_INTENTS)}`);
      continue;
    }

    let note = '';
    if (item.note == null) {
      note = '';
    } else if (typeof item.note === 'string') {
      const trimmed = item.note.trim();
      if (trimmed.length > MAX_BOX_NOTE_CHARS) {
        if (strict) {
          throw new Error(`${itemLabel}.note exceeds ${MAX_BOX_NOTE_CHARS} characters (got ${trimmed.length})`);
        }
        note = trimmed.slice(0, MAX_BOX_NOTE_CHARS);
      } else {
        note = trimmed;
      }
    } else {
      if (strict) throw new Error(`${itemLabel}.note must be text`);
      note = '';
    }

    const rawKfs = item.keyframes;
    if (!Array.isArray(rawKfs) || !rawKfs.length) {
      if (strict) throw new Error(`${itemLabel}.keyframes must be a nonempty list`);
      continue;
    }

    let normKfs = [];
    if (strict) {
      let prevFrame = null;
      let hasVisible = false;
      for (let kidx = 0; kidx < rawKfs.length; kidx++) {
        const kf = rawKfs[kidx];
        const kfLabel = `${itemLabel}.keyframes[${kidx}]`;
        if (!isRecord(kf)) throw new Error(`${kfLabel} must be an object`);
        const kfFrame = kf.frame;
        if (!isInt(kfFrame)) throw new Error(`${kfLabel}.frame must be an integer`);
        if (kfFrame < minFrame) throw new Error(`${kfLabel}.frame (${kfFrame}) must be >= ${minFrame}`);
        if (maxFrame != null && kfFrame >= maxFrame) {
          throw new Error(`${kfLabel}.frame (${kfFrame}) must be < ${maxFrame}`);
        }
        if (prevFrame != null && kfFrame <= prevFrame) {
          throw new Error(
            `${itemLabel}.keyframes frames must be strictly ascending (got ${kfFrame} after ${prevFrame})`,
          );
        }
        prevFrame = kfFrame;

        let visible = true;
        if (kf.visible !== undefined && kf.visible !== null) {
          if (typeof kf.visible !== 'boolean') throw new Error(`${kfLabel}.visible must be true or false`);
          visible = kf.visible;
        }

        let normBbox = null;
        if (visible) {
          normBbox = validateBbox(kf.bbox, { strict: true, label: `${kfLabel}.bbox` });
          hasVisible = true;
        } else if (kf.bbox != null) {
          normBbox = validateBbox(kf.bbox, { strict: true, label: `${kfLabel}.bbox` });
        }

        normKfs.push({ frame: kfFrame, bbox: normBbox, visible });
      }
      if (!hasVisible) throw new Error(`${itemLabel} must have at least one visible keyframe`);
    } else {
      const byFrame = new Map();
      for (const kf of rawKfs) {
        if (!isRecord(kf) || !isInt(kf.frame)) continue;
        const kfFrame = kf.frame;
        if (kfFrame < minFrame) continue;
        if (maxFrame != null && kfFrame >= maxFrame) continue;
        if (byFrame.has(kfFrame)) continue;
        const visible = kf.visible === false ? false : true;
        const normBbox = kf.bbox != null ? validateBbox(kf.bbox, { strict: false }) : null;
        if (visible && !normBbox) continue;
        byFrame.set(kfFrame, { frame: kfFrame, bbox: normBbox, visible });
      }
      normKfs = [...byFrame.values()].sort((a, b) => a.frame - b.frame);
      if (!normKfs.some((kf) => kf.visible)) continue;
    }

    seenIds.add(boxId);
    normalized.push({
      id: boxId,
      intent,
      note,
      keyframes: normKfs,
    });
  }

  return normalized;
}

/**
 * Evaluate a visual box at clip-local `frame`.
 * Returns `{ visible, bbox, isKeyframe }`.
 * Mirrors `h3_continuity/visual_boxes.py:evaluate_box_at_frame` 1:1.
 */
export function evaluateBoxAtFrame(box, frame) {
  const rawKfs = isRecord(box) ? box.keyframes : null;
  if (!Array.isArray(rawKfs) || !rawKfs.length) {
    return { visible: false, bbox: null, isKeyframe: false };
  }
  const f = Number(frame);
  if (!Number.isFinite(f)) {
    return { visible: false, bbox: null, isKeyframe: false };
  }

  const ordered = [...rawKfs].sort((a, b) => a.frame - b.frame);
  const first = ordered[0];
  if (f <= first.frame) {
    const vis = first.visible !== false;
    return {
      visible: vis,
      bbox: vis ? copyBbox(first) : null,
      isKeyframe: f === first.frame,
    };
  }

  const last = ordered[ordered.length - 1];
  if (f >= last.frame) {
    const vis = last.visible !== false;
    return {
      visible: vis,
      bbox: vis ? copyBbox(last) : null,
      isKeyframe: f === last.frame,
    };
  }

  for (let i = 0; i < ordered.length - 1; i++) {
    const k0 = ordered[i];
    const k1 = ordered[i + 1];
    if (k0.frame <= f && f < k1.frame) {
      const isKeyframe = f === k0.frame;
      const vis0 = k0.visible !== false;
      if (!vis0) {
        return { visible: false, bbox: null, isKeyframe };
      }
      const b0 = copyBbox(k0);
      const vis1 = k1.visible !== false;
      if (!vis1 || !b0) {
        return { visible: true, bbox: b0, isKeyframe };
      }
      const b1 = copyBbox(k1);
      if (!b1) {
        return { visible: true, bbox: b0, isKeyframe };
      }
      const span = k1.frame - k0.frame;
      const t = span <= 0 ? 0 : (f - k0.frame) / span;
      const interp = [
        b0[0] + t * (b1[0] - b0[0]),
        b0[1] + t * (b1[1] - b0[1]),
        b0[2] + t * (b1[2] - b0[2]),
        b0[3] + t * (b1[3] - b0[3]),
      ];
      return { visible: true, bbox: interp, isKeyframe };
    }
  }

  return { visible: false, bbox: null, isKeyframe: false };
}

function fallbackVisibleBbox(box, frame) {
  const ev = evaluateBoxAtFrame(box, frame);
  if (ev.bbox) return ev.bbox;
  const kfs = Array.isArray(box?.keyframes) ? [...box.keyframes].sort((a, b) => a.frame - b.frame) : [];
  let best = null;
  let bestDist = Infinity;
  for (const kf of kfs) {
    const b = copyBbox(kf);
    if (!b) continue;
    const dist = Math.abs(kf.frame - frame);
    if (dist < bestDist) {
      bestDist = dist;
      best = b;
    }
  }
  return best;
}

/**
 * Insert or update a keyframe on `box` at integer `frame` in sorted ascending order.
 * Pure (returns a cloned box). Blocks hiding if that would leave zero `visible: true` keyframes.
 */
export function upsertBoxKeyframe(box, frame, { bbox, visible } = {}) {
  if (!isRecord(box) || !Array.isArray(box.keyframes)) {
    throw new Error('box must be a visual box object with keyframes');
  }
  const f = Math.round(Number(frame));
  if (!Number.isInteger(f) || f < 0) {
    throw new Error('Keyframe frame must be a nonnegative integer');
  }

  const next = structuredClone(box);
  const kfs = [...next.keyframes].sort((a, b) => a.frame - b.frame);
  const existingIdx = kfs.findIndex((kf) => kf.frame === f);
  const existing = existingIdx >= 0 ? kfs[existingIdx] : null;

  let nextVisible;
  if (visible !== undefined) {
    nextVisible = Boolean(visible);
  } else if (existing) {
    nextVisible = bbox !== undefined ? true : existing.visible !== false;
  } else {
    nextVisible = true;
  }

  let nextBbox = null;
  if (nextVisible) {
    if (bbox !== undefined) {
      nextBbox = clampBbox(bbox);
      if (!nextBbox) throw new Error('Visible keyframe requires a valid [x, y, w, h] bbox');
    } else {
      nextBbox = copyBbox(existing) ?? fallbackVisibleBbox(box, f);
      if (!nextBbox) throw new Error('Visible keyframe requires a valid [x, y, w, h] bbox');
    }
  } else if (bbox !== undefined) {
    nextBbox = bbox == null ? null : clampBbox(bbox);
  } else {
    nextBbox = copyBbox(existing);
  }

  const entry = { frame: f, bbox: nextBbox, visible: nextVisible };
  if (existingIdx >= 0) {
    kfs[existingIdx] = entry;
  } else {
    kfs.push(entry);
    kfs.sort((a, b) => a.frame - b.frame);
  }

  // Never allow leaving zero visible: true keyframes on a box.
  if (!kfs.some((kf) => kf.visible !== false)) {
    return structuredClone(box);
  }

  next.keyframes = kfs;
  return next;
}

/**
 * Delete the keyframe at `frame` from `box`.
 * Pure (returns a cloned box). Blocked (returns unchanged copy) if deleting it would leave
 * zero `visible: true` keyframes.
 */
export function deleteBoxKeyframe(box, frame) {
  if (!isRecord(box) || !Array.isArray(box.keyframes)) {
    throw new Error('box must be a visual box object with keyframes');
  }
  const f = Math.round(Number(frame));
  const kfs = [...box.keyframes].sort((a, b) => a.frame - b.frame);
  const idx = kfs.findIndex((kf) => kf.frame === f);
  if (idx < 0) return structuredClone(box);

  const remaining = kfs.filter((kf) => kf.frame !== f);
  if (!remaining.some((kf) => kf.visible !== false)) {
    return structuredClone(box);
  }

  const next = structuredClone(box);
  next.keyframes = remaining;
  return next;
}

export function canDeleteBoxKeyframe(box, frame) {
  if (!isRecord(box) || !Array.isArray(box.keyframes)) return false;
  const f = Math.round(Number(frame));
  if (!box.keyframes.some((kf) => kf.frame === f)) return false;
  return box.keyframes.some((kf) => kf.frame !== f && kf.visible !== false);
}

export function canHideBoxAtFrame(box, frame) {
  if (!isRecord(box) || !Array.isArray(box.keyframes)) return false;
  const f = Math.round(Number(frame));
  return box.keyframes.some((kf) => kf.frame !== f && kf.visible !== false);
}

/**
 * Rebase `boxes` onto `[keepIn, keepOut)` shifted by `-shift` (or mapped via `mapFrame`).
 * Mirrors `h3_continuity/visual_boxes.py:rebase_visual_boxes_for_range` 1:1.
 */
export function rebaseVisualBoxesForRange(boxes, keepIn, keepOut, shift = 0, { mapFrame = null, reverse = false } = {}) {
  if (!Array.isArray(boxes) || !boxes.length) return null;
  if (!isInt(keepIn) || !isInt(keepOut) || keepOut <= keepIn) return null;

  const shiftVal = isInt(shift) ? shift : 0;
  const mapFn = typeof mapFrame === 'function' ? mapFrame : null;
  const lastKeep = keepOut - 1;
  const isReversed = Boolean(reverse) || (
    mapFn !== null && lastKeep > keepIn && mapFn(keepIn) > mapFn(lastKeep)
  );
  const rebased = [];

  for (const box of boxes) {
    if (!isRecord(box) || !Array.isArray(box.keyframes) || !box.keyframes.length) continue;
    const origKfs = box.keyframes
      .filter((kf) => isRecord(kf) && isInt(kf.frame))
      .sort((a, b) => a.frame - b.frame);
    if (!origKfs.length) continue;

    const evalBox = { ...box, keyframes: origKfs };
    const hasBefore = origKfs.some((kf) => kf.frame < keepIn);
    const hasAfter = origKfs.some((kf) => kf.frame >= keepOut);

    const keptByFrame = new Map();
    for (const kf of origKfs) {
      if (kf.frame >= keepIn && kf.frame < keepOut && !keptByFrame.has(kf.frame)) {
        keptByFrame.set(kf.frame, structuredClone(kf));
      }
    }

    if (hasBefore && !keptByFrame.has(keepIn)) {
      const evStart = evaluateBoxAtFrame(evalBox, keepIn);
      keptByFrame.set(keepIn, {
        frame: keepIn,
        bbox: evStart.bbox,
        visible: evStart.visible,
      });
    }

    if (hasAfter && !keptByFrame.has(lastKeep)) {
      const evEnd = evaluateBoxAtFrame(evalBox, lastKeep);
      if (isReversed) {
        keptByFrame.set(lastKeep, {
          frame: lastKeep,
          bbox: evEnd.bbox,
          visible: evEnd.visible,
        });
      } else {
        let lastKeptVis = null;
        if (keptByFrame.size) {
          const maxKey = Math.max(...keptByFrame.keys());
          lastKeptVis = keptByFrame.get(maxKey).visible !== false;
        }
        if (evEnd.visible || lastKeptVis === null || lastKeptVis) {
          keptByFrame.set(lastKeep, {
            frame: lastKeep,
            bbox: evEnd.bbox,
            visible: evEnd.visible,
          });
        }
      }
    }

    let orderedForMap;
    if (isReversed) {
      const srcKfs = [...keptByFrame.values()].sort((a, b) => a.frame - b.frame);
      const revByFrame = new Map();
      for (const kf of srcKfs) {
        if (kf.visible !== false) {
          revByFrame.set(kf.frame, {
            frame: kf.frame,
            bbox: copyBbox(kf),
            visible: true,
          });
        }
      }
      let idx = 0;
      const count = srcKfs.length;
      while (idx < count) {
        if (srcKfs[idx].visible !== false) {
          idx += 1;
          continue;
        }
        const runStart = idx === 0 ? keepIn : srcKfs[idx].frame;
        let endIdx = idx;
        while (endIdx + 1 < count && srcKfs[endIdx + 1].visible === false) {
          endIdx += 1;
        }
        const runEnd = endIdx === count - 1 ? keepOut : srcKfs[endIdx + 1].frame;
        revByFrame.set(runEnd - 1, {
          frame: runEnd - 1,
          bbox: null,
          visible: false,
        });
        if (runStart > keepIn) {
          const evPrev = evaluateBoxAtFrame(evalBox, runStart - 1);
          revByFrame.set(runStart - 1, {
            frame: runStart - 1,
            bbox: evPrev.bbox,
            visible: evPrev.visible,
          });
        }
        idx = endIdx + 1;
      }
      orderedForMap = [...revByFrame.values()].sort((a, b) => b.frame - a.frame);
    } else {
      orderedForMap = [...keptByFrame.values()].sort((a, b) => a.frame - b.frame);
    }

    const byMapped = new Map();
    for (const kf of orderedForMap) {
      const nextFrame = mapFn ? mapFn(kf.frame) : kf.frame - shiftVal;
      const vis = kf.visible !== false;
      const prev = byMapped.get(nextFrame);
      if (!prev || (!prev.visible && vis)) {
        byMapped.set(nextFrame, {
          frame: nextFrame,
          bbox: copyBbox(kf),
          visible: vis,
        });
      }
    }
    const shiftedKfs = [...byMapped.values()].sort((a, b) => a.frame - b.frame);

    if (!shiftedKfs.some((kf) => kf.visible)) continue;

    const nextBox = structuredClone(box);
    nextBox.keyframes = shiftedKfs;
    rebased.push(nextBox);
  }

  return rebased.length ? rebased : null;
}

/**
 * Compute the rendered `<video>` content rectangle inside `stage` for `object-fit: contain`.
 * Returns `{ left, top, width, height }` relative to `stageRect`.
 * When `videoWidth` or `videoHeight` is 0 / unloaded, returns `videoRect` offset relative to `stageRect`.
 */
export function computeVideoContentRect(stageRect, videoRect, videoWidth, videoHeight) {
  const sLeft = Number.isFinite(stageRect?.left) ? stageRect.left : 0;
  const sTop = Number.isFinite(stageRect?.top) ? stageRect.top : 0;
  const vLeft = Number.isFinite(videoRect?.left) ? videoRect.left : sLeft;
  const vTop = Number.isFinite(videoRect?.top) ? videoRect.top : sTop;
  const vWidth = Number.isFinite(videoRect?.width) && videoRect.width > 0 ? videoRect.width : 0;
  const vHeight = Number.isFinite(videoRect?.height) && videoRect.height > 0 ? videoRect.height : 0;
  const baseLeft = vLeft - sLeft;
  const baseTop = vTop - sTop;

  const vw = Number(videoWidth);
  const vh = Number(videoHeight);
  if (!Number.isFinite(vw) || !Number.isFinite(vh) || vw <= 0 || vh <= 0 || vWidth <= 0 || vHeight <= 0) {
    return { left: baseLeft, top: baseTop, width: vWidth, height: vHeight };
  }

  const containerAspect = vWidth / vHeight;
  const videoAspect = vw / vh;
  let width;
  let height;
  if (videoAspect > containerAspect) {
    width = vWidth;
    height = vWidth / videoAspect;
  } else {
    height = vHeight;
    width = vHeight * videoAspect;
  }
  const left = baseLeft + (vWidth - width) / 2;
  const top = baseTop + (vHeight - height) / 2;
  return { left, top, width, height };
}

function nextFreeBoxId(boxes) {
  const used = new Set(boxes.map((b) => b.id));
  for (let id = 1; id <= MAX_VISUAL_BOXES; id++) {
    if (!used.has(id)) return id;
  }
  return null;
}

function isTextInputTarget(target) {
  const tag = target?.tagName?.toUpperCase?.() ?? '';
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT';
}

function resizeBbox(origBbox, handle, dx, dy) {
  let [x0, y0, w0, h0] = origBbox;
  let x1 = x0 + w0;
  let y1 = y0 + h0;

  if (handle.includes('w')) x0 = Math.max(0, Math.min(x1 - MIN_BOX_SIZE, x0 + dx));
  if (handle.includes('e')) x1 = Math.min(1, Math.max(x0 + MIN_BOX_SIZE, x1 + dx));
  if (handle.includes('n')) y0 = Math.max(0, Math.min(y1 - MIN_BOX_SIZE, y0 + dy));
  if (handle.includes('s')) y1 = Math.min(1, Math.max(y0 + MIN_BOX_SIZE, y1 + dy));

  return clampBbox([x0, y0, x1 - x0, y1 - y0]);
}

function makeButton(className, label, { iconName = null, dotClass = null, title = '', onClick = null } = {}) {
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = className;
  if (title) btn.title = title;
  if (dotClass) {
    const dot = document.createElement('span');
    dot.className = `h3csa-dot ${dotClass}`;
    dot.setAttribute('aria-hidden', 'true');
    btn.append(dot);
  } else if (iconName) {
    btn.append(icon(iconName));
  }
  const span = document.createElement('span');
  setText(span, label);
  btn.append(span);
  if (onClick) btn.addEventListener('click', onClick);
  return { btn, labelSpan: span };
}

/**
 * Shared interactive Stage bounding-box overlay mounted inside `Studio.stage`.
 * Keeps pointer capture confined strictly to the video content surface + floating top toolbar
 * so bottom Timeline transport scrubbing remains live.
 */
export class StageAnnotationsOverlay {
  constructor() {
    this._open = false;
    this._stage = null;
    this._getVideo = null;
    this._getFrame = null;
    this._minFrame = 0;
    this._maxFrame = null;
    this._readOnly = false;
    this._onChange = null;
    this._onClose = null;

    this._boxes = [];
    this._selectedId = null;
    this._draftIntent = 'change';
    this._currentFrame = 0;
    this._contentRect = { left: 0, top: 0, width: 0, height: 0 };

    this._overlay = null;
    this._toolbar = null;
    this._surface = null;
    this._draftEl = null;
    this._controls = null;

    this._observedVideo = null;
    this._resizeObserver = null;
    this._drag = null;

    this._boundUpdateLayout = () => this._updateLayout();
    this._boundDocumentKeyDown = (event) => this._onDocumentKeyDown(event);
    this._boundOverlayKeyDown = (event) => this._onOverlayKeyDown(event);
    this._boundSurfacePointerDown = (event) => this._onSurfacePointerDown(event);
    this._boundSurfacePointerMove = (event) => this._onSurfacePointerMove(event);
    this._boundSurfacePointerUp = (event) => this._onSurfacePointerUp(event);
  }

  isOpen() {
    return this._open;
  }

  open({
    stage,
    getVideo = null,
    getFrame = () => 0,
    minFrame = 0,
    maxFrame = null,
    boxes = [],
    readOnly = false,
    onChange = null,
    onClose = null,
  } = {}) {
    if (!stage) throw new Error('StageAnnotationsOverlay.open requires a stage element');
    if (this._open) this.close();

    ensureOverlayStyle();
    this._open = true;
    this._stage = stage;
    this._getVideo = typeof getVideo === 'function' ? getVideo : null;
    this._getFrame = typeof getFrame === 'function' ? getFrame : () => 0;
    this._minFrame = isInt(minFrame) && minFrame >= 0 ? minFrame : 0;
    this._maxFrame = isInt(maxFrame) && maxFrame > this._minFrame ? maxFrame : null;
    this._readOnly = Boolean(readOnly);
    this._onChange = typeof onChange === 'function' ? onChange : null;
    this._onClose = typeof onClose === 'function' ? onClose : null;

    this._boxes = normalizeVisualBoxes(boxes, {
      minFrame: this._minFrame,
      maxFrame: this._maxFrame,
      strict: false,
    });
    this._selectedId = this._boxes[0]?.id ?? null;
    this._draftIntent = this._boxes[0]?.intent ?? 'change';
    this._currentFrame = this._clampFrame(this._getFrame());

    this._buildDom();
    this._stage.append(this._overlay);

    if (typeof ResizeObserver === 'function') {
      this._resizeObserver = new ResizeObserver(this._boundUpdateLayout);
      this._resizeObserver.observe(this._stage);
    }
    this._bindVideo(this._resolveVideo());
    if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
      window.addEventListener('resize', this._boundUpdateLayout);
    }
    if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
      document.addEventListener('keydown', this._boundDocumentKeyDown);
    }

    this._updateLayout();
    this._render();
  }

  setBoxes(boxes) {
    if (!this._open) return;
    this._boxes = normalizeVisualBoxes(boxes, {
      minFrame: this._minFrame,
      maxFrame: this._maxFrame,
      strict: false,
    });
    if (this._selectedId != null && !this._boxes.some((b) => b.id === this._selectedId)) {
      this._selectedId = this._boxes[0]?.id ?? null;
    }
    this._render();
  }

  syncFrame(frame) {
    if (!this._open) return;
    const raw = frame !== undefined ? frame : this._getFrame?.();
    this._currentFrame = this._clampFrame(raw);
    this._bindVideo(this._resolveVideo());
    this._updateLayout();
    this._render();
  }

  selectBox(boxId) {
    if (!this._open) return;
    const found = this._boxes.find((b) => b.id === boxId);
    this._selectedId = found ? found.id : null;
    if (found) this._draftIntent = found.intent;
    this._render();
  }

  close() {
    if (!this._open) return;
    this._open = false;
    this._drag = null;

    if (this._resizeObserver) {
      this._resizeObserver.disconnect();
      this._resizeObserver = null;
    }
    this._bindVideo(null);
    if (typeof window !== 'undefined' && typeof window.removeEventListener === 'function') {
      window.removeEventListener('resize', this._boundUpdateLayout);
    }
    if (typeof document !== 'undefined' && typeof document.removeEventListener === 'function') {
      document.removeEventListener('keydown', this._boundDocumentKeyDown);
    }
    if (this._overlay) {
      this._overlay.removeEventListener('keydown', this._boundOverlayKeyDown);
      this._overlay.remove();
      this._overlay = null;
    }
    this._toolbar = null;
    this._surface = null;
    this._draftEl = null;
    this._controls = null;
    this._stage = null;

    const cb = this._onClose;
    this._onClose = null;
    cb?.();
  }

  _clampFrame(frame) {
    let f = Math.round(Number(frame));
    if (!Number.isFinite(f)) f = this._minFrame;
    if (f < this._minFrame) f = this._minFrame;
    if (this._maxFrame != null && f >= this._maxFrame) f = this._maxFrame - 1;
    return f;
  }

  _resolveVideo() {
    if (this._getVideo) {
      const video = this._getVideo();
      if (video) return video;
    }
    return this._stage?.querySelector?.('video:not(.h3cx-live)')
      ?? this._stage?.querySelector?.('video')
      ?? null;
  }

  _bindVideo(video) {
    if (this._observedVideo === video) return;
    if (this._observedVideo) {
      this._observedVideo.removeEventListener?.('loadedmetadata', this._boundUpdateLayout);
      this._resizeObserver?.unobserve?.(this._observedVideo);
    }
    this._observedVideo = video ?? null;
    if (this._observedVideo) {
      this._observedVideo.addEventListener?.('loadedmetadata', this._boundUpdateLayout);
      this._resizeObserver?.observe?.(this._observedVideo);
    }
  }

  _updateLayout() {
    if (!this._open || !this._stage || !this._surface) return;
    const stageRect = typeof this._stage.getBoundingClientRect === 'function'
      ? this._stage.getBoundingClientRect()
      : { left: 0, top: 0, width: 0, height: 0 };
    const video = this._resolveVideo();
    this._bindVideo(video);
    const videoRect = video && typeof video.getBoundingClientRect === 'function'
      ? video.getBoundingClientRect()
      : stageRect;
    const vw = Number(video?.videoWidth) || 0;
    const vh = Number(video?.videoHeight) || 0;

    this._contentRect = computeVideoContentRect(stageRect, videoRect, vw, vh);
    this._surface.style.left = `${this._contentRect.left}px`;
    this._surface.style.top = `${this._contentRect.top}px`;
    this._surface.style.width = `${this._contentRect.width}px`;
    this._surface.style.height = `${this._contentRect.height}px`;
  }

  _buildDom() {
    const overlay = document.createElement('div');
    overlay.className = 'h3csa-overlay';
    overlay.tabIndex = -1;
    overlay.setAttribute('role', 'region');
    overlay.setAttribute('aria-label', 'Stage visual feedback boxes');
    overlay.addEventListener('keydown', this._boundOverlayKeyDown);

    const toolbarWrap = document.createElement('div');
    toolbarWrap.className = 'h3csa-toolbar-wrap';

    const toolbar = document.createElement('div');
    toolbar.className = 'h3csa-toolbar';
    toolbar.setAttribute('role', 'toolbar');
    toolbar.setAttribute('aria-label', 'Visual box tools');

    const changeBtn = makeButton('h3csa-btn', 'Change', {
      dotClass: 'h3csa-dot-change',
      title: 'Mark region to change (red)',
      onClick: () => this._setIntent('change'),
    });
    changeBtn.btn.dataset.saIntent = 'change';

    const keepBtn = makeButton('h3csa-btn', 'Keep', {
      dotClass: 'h3csa-dot-keep',
      title: 'Mark region to preserve (green)',
      onClick: () => this._setIntent('keep'),
    });
    keepBtn.btn.dataset.saIntent = 'keep';

    const noteInput = document.createElement('input');
    noteInput.type = 'text';
    noteInput.className = 'h3csa-note';
    noteInput.setAttribute('maxlength', String(MAX_BOX_NOTE_CHARS));
    noteInput.setAttribute('placeholder', 'Note for selected box (optional)');
    noteInput.setAttribute('aria-label', 'Selected box note');
    noteInput.addEventListener('input', () => this._onNoteInput());
    noteInput.addEventListener('blur', () => this._syncToolbar());

    const hideBtn = makeButton('h3csa-btn', `Hide at f${this._currentFrame}`, {
      iconName: 'eyeOff',
      title: 'Toggle occlusion visibility at the current frame',
      onClick: () => this._toggleVisibleAtCurrentFrame(),
    });
    hideBtn.btn.dataset.saAction = 'toggle-visible';

    const delKfBtn = makeButton('h3csa-btn', 'Delete keyframe', {
      iconName: 'marker',
      title: 'Delete keyframe at current frame',
      onClick: () => this._deleteCurrentKeyframe(),
    });
    delKfBtn.btn.dataset.saAction = 'delete-keyframe';

    const delBoxBtn = makeButton('h3csa-btn', 'Delete box', {
      iconName: 'trash',
      title: 'Delete selected box',
      onClick: () => this._deleteSelectedBox(),
    });
    delBoxBtn.btn.dataset.saAction = 'delete-box';

    const clearBtn = makeButton('h3csa-btn', 'Clear all', {
      iconName: 'close',
      title: 'Remove all boxes',
      onClick: () => this._clearAllBoxes(),
    });
    clearBtn.btn.dataset.saAction = 'clear-all';

    const doneBtn = makeButton('h3csa-btn h3csa-btn-primary', 'Done', {
      iconName: 'check',
      title: 'Finish editing boxes (Esc)',
      onClick: () => this.close(),
    });
    doneBtn.btn.dataset.saAction = 'done';

    const sep1 = document.createElement('span');
    sep1.className = 'h3csa-sep';
    sep1.setAttribute('aria-hidden', 'true');
    const sep2 = document.createElement('span');
    sep2.className = 'h3csa-sep';
    sep2.setAttribute('aria-hidden', 'true');

    toolbar.append(
      changeBtn.btn,
      keepBtn.btn,
      noteInput,
      sep1,
      hideBtn.btn,
      delKfBtn.btn,
      delBoxBtn.btn,
      clearBtn.btn,
      sep2,
      doneBtn.btn,
    );
    toolbarWrap.append(toolbar);

    const surface = document.createElement('div');
    surface.className = `h3csa-surface${this._readOnly ? ' h3csa-readonly' : ''}`;
    surface.setAttribute('role', 'group');
    surface.setAttribute('aria-label', 'Video bounding-box canvas');
    surface.addEventListener('pointerdown', this._boundSurfacePointerDown);
    surface.addEventListener('pointermove', this._boundSurfacePointerMove);
    surface.addEventListener('pointerup', this._boundSurfacePointerUp);
    surface.addEventListener('pointercancel', this._boundSurfacePointerUp);

    overlay.append(surface, toolbarWrap);

    this._overlay = overlay;
    this._toolbar = toolbar;
    this._surface = surface;
    this._controls = {
      changeBtn: changeBtn.btn,
      keepBtn: keepBtn.btn,
      noteInput,
      hideBtn: hideBtn.btn,
      hideLabel: hideBtn.labelSpan,
      delKfBtn: delKfBtn.btn,
      delBoxBtn: delBoxBtn.btn,
      clearBtn: clearBtn.btn,
      doneBtn: doneBtn.btn,
    };
  }

  _selectedBox() {
    return this._boxes.find((b) => b.id === this._selectedId) ?? null;
  }

  _emitChange() {
    this._render();
    this._onChange?.(structuredClone(this._boxes));
  }

  _setIntent(intent) {
    if (!VISUAL_BOX_INTENTS.includes(intent)) return;
    this._draftIntent = intent;
    const selected = this._selectedBox();
    if (selected && !this._readOnly && selected.intent !== intent) {
      selected.intent = intent;
      this._emitChange();
    } else {
      this._syncToolbar();
    }
  }

  _onNoteInput() {
    const selected = this._selectedBox();
    if (!selected || this._readOnly) return;
    let raw = String(this._controls.noteInput.value ?? '');
    if (raw.length > MAX_BOX_NOTE_CHARS) {
      raw = raw.slice(0, MAX_BOX_NOTE_CHARS);
      this._controls.noteInput.value = raw;
    }
    const clamped = raw.trim().slice(0, MAX_BOX_NOTE_CHARS);
    selected.note = clamped;
    this._renderBoxes();
    this._onChange?.(structuredClone(this._boxes));
  }

  _toggleVisibleAtCurrentFrame() {
    const selected = this._selectedBox();
    if (!selected || this._readOnly) return;
    const ev = evaluateBoxAtFrame(selected, this._currentFrame);
    const nextVisible = !ev.visible;
    if (!nextVisible && !canHideBoxAtFrame(selected, this._currentFrame)) return;

    const updated = upsertBoxKeyframe(selected, this._currentFrame, {
      visible: nextVisible,
      ...(nextVisible ? { bbox: fallbackVisibleBbox(selected, this._currentFrame) } : {}),
    });
    const idx = this._boxes.findIndex((b) => b.id === selected.id);
    if (idx >= 0) this._boxes[idx] = updated;
    this._emitChange();
  }

  _deleteCurrentKeyframe() {
    const selected = this._selectedBox();
    if (!selected || this._readOnly) return;
    if (!canDeleteBoxKeyframe(selected, this._currentFrame)) return;
    const updated = deleteBoxKeyframe(selected, this._currentFrame);
    const idx = this._boxes.findIndex((b) => b.id === selected.id);
    if (idx >= 0) this._boxes[idx] = updated;
    this._emitChange();
  }

  _deleteSelectedBox() {
    if (this._readOnly || this._selectedId == null) return;
    const prevLen = this._boxes.length;
    this._boxes = this._boxes.filter((b) => b.id !== this._selectedId);
    if (this._boxes.length === prevLen) return;
    this._selectedId = this._boxes[0]?.id ?? null;
    this._emitChange();
  }

  _clearAllBoxes() {
    if (this._readOnly || !this._boxes.length) return;
    this._boxes = [];
    this._selectedId = null;
    this._emitChange();
  }

  _syncToolbar() {
    if (!this._controls) return;
    const selected = this._selectedBox();
    const activeIntent = selected?.intent ?? this._draftIntent;
    const ev = selected ? evaluateBoxAtFrame(selected, this._currentFrame) : null;

    this._controls.changeBtn.setAttribute('aria-pressed', String(activeIntent === 'change'));
    this._controls.keepBtn.setAttribute('aria-pressed', String(activeIntent === 'keep'));
    this._controls.changeBtn.disabled = this._readOnly;
    this._controls.keepBtn.disabled = this._readOnly;

    this._controls.noteInput.disabled = this._readOnly || !selected;
    const targetNote = selected ? (selected.note ?? '') : '';
    if (this._controls.noteInput.value !== targetNote && document?.activeElement !== this._controls.noteInput) {
      this._controls.noteInput.value = targetNote;
    }

    const hideText = ev && !ev.visible
      ? `Show at f${this._currentFrame}`
      : `Hide at f${this._currentFrame}`;
    setText(this._controls.hideLabel, hideText);
    this._controls.hideBtn.disabled = this._readOnly
      || !selected
      || (ev?.visible && !canHideBoxAtFrame(selected, this._currentFrame));

    this._controls.delKfBtn.disabled = this._readOnly
      || !selected
      || !ev?.isKeyframe
      || !canDeleteBoxKeyframe(selected, this._currentFrame);

    this._controls.delBoxBtn.disabled = this._readOnly || !selected;
    this._controls.clearBtn.disabled = this._readOnly || !this._boxes.length;
  }

  _renderBoxes() {
    if (!this._surface) return;
    const children = [];

    for (const box of this._boxes) {
      const isSelected = box.id === this._selectedId;
      const ev = evaluateBoxAtFrame(box, this._currentFrame);
      const isGhost = !ev.visible;
      if (isGhost && !isSelected) continue;

      const bbox = ev.visible ? ev.bbox : fallbackVisibleBbox(box, this._currentFrame);
      if (!bbox) continue;

      const [x, y, w, h] = bbox;
      const boxEl = document.createElement('div');
      boxEl.className = [
        'h3csa-box',
        box.intent === 'keep' ? 'h3csa-intent-keep' : 'h3csa-intent-change',
        isSelected ? 'h3csa-selected' : '',
        isGhost ? 'h3csa-box-ghost' : '',
      ].filter(Boolean).join(' ');
      boxEl.dataset.boxId = String(box.id);
      if (y < 0.06) boxEl.dataset.badgeInside = 'true';
      boxEl.tabIndex = 0;
      boxEl.setAttribute('role', 'button');
      boxEl.setAttribute(
        'aria-label',
        `Box #${box.id} (${box.intent})${isGhost ? ' hidden at this frame' : ''}${box.note ? `: ${box.note}` : ''}`,
      );
      boxEl.style.left = `${x * 100}%`;
      boxEl.style.top = `${y * 100}%`;
      boxEl.style.width = `${w * 100}%`;
      boxEl.style.height = `${h * 100}%`;

      const badge = document.createElement('span');
      badge.className = 'h3csa-badge';
      const notePreview = box.note ? ` ${box.note}` : '';
      setText(badge, `#${box.id}${isGhost ? ' (hidden)' : ''}${notePreview}`);
      boxEl.append(badge);

      if (ev.isKeyframe) {
        const dot = document.createElement('span');
        dot.className = 'h3csa-kf-dot';
        dot.setAttribute('aria-hidden', 'true');
        boxEl.append(dot);
      }

      if (isSelected && !this._readOnly && !isGhost) {
        for (const handle of HANDLES) {
          const handleEl = document.createElement('div');
          handleEl.className = 'h3csa-handle';
          handleEl.dataset.handle = handle;
          handleEl.dataset.boxId = String(box.id);
          handleEl.setAttribute('aria-label', HANDLE_LABELS[handle]);
          boxEl.append(handleEl);
        }
      }

      children.push(boxEl);
    }

    if (this._draftEl) children.push(this._draftEl);
    this._surface.replaceChildren(...children);
  }

  _render() {
    this._syncToolbar();
    this._renderBoxes();
  }

  _pointNorm(event) {
    const stageRect = typeof this._stage?.getBoundingClientRect === 'function'
      ? this._stage.getBoundingClientRect()
      : { left: 0, top: 0, width: 0, height: 0 };
    const left = stageRect.left + this._contentRect.left;
    const top = stageRect.top + this._contentRect.top;
    const width = this._contentRect.width || 1;
    const height = this._contentRect.height || 1;
    const nx = Math.max(0, Math.min(1, ((Number(event.clientX) || 0) - left) / width));
    const ny = Math.max(0, Math.min(1, ((Number(event.clientY) || 0) - top) / height));
    return { x: nx, y: ny };
  }

  _capturePointer(pointerId) {
    if (pointerId == null || !this._surface?.setPointerCapture) return;
    try { this._surface.setPointerCapture(pointerId); } catch {}
  }

  _releasePointer(pointerId) {
    if (pointerId == null || !this._surface?.releasePointerCapture) return;
    try {
      if (this._surface.hasPointerCapture?.(pointerId) !== false) {
        this._surface.releasePointerCapture(pointerId);
      }
    } catch {}
  }

  _onSurfacePointerDown(event) {
    if (event.button != null && event.button !== 0) return;
    event.preventDefault?.();

    const target = event.target;
    const handleNode = target?.closest?.('[data-handle]') ?? target;
    const boxNode = target?.closest?.('[data-box-id]') ?? target;
    const handle = handleNode?.dataset?.handle ?? null;
    const rawBoxId = handleNode?.dataset?.boxId ?? boxNode?.dataset?.boxId ?? null;
    const targetBoxId = rawBoxId != null ? Number(rawBoxId) : null;
    const pt = this._pointNorm(event);

    if (handle && Number.isInteger(targetBoxId)) {
      const box = this._boxes.find((b) => b.id === targetBoxId);
      if (!box) return;
      this._selectedId = box.id;
      this._draftIntent = box.intent;
      this._overlay?.focus?.({ preventScroll: true });
      if (this._readOnly) {
        this._render();
        return;
      }
      const ev = evaluateBoxAtFrame(box, this._currentFrame);
      const startBbox = ev.bbox ?? fallbackVisibleBbox(box, this._currentFrame);
      if (!startBbox) return;
      this._capturePointer(event.pointerId);
      this._drag = {
        mode: 'resize',
        pointerId: event.pointerId,
        boxId: box.id,
        handle,
        startPt: pt,
        origBbox: startBbox,
        moved: false,
      };
      this._render();
      return;
    }

    if (Number.isInteger(targetBoxId)) {
      const box = this._boxes.find((b) => b.id === targetBoxId);
      if (!box) return;
      this._selectedId = box.id;
      this._draftIntent = box.intent;
      this._overlay?.focus?.({ preventScroll: true });
      if (this._readOnly) {
        this._render();
        return;
      }
      const ev = evaluateBoxAtFrame(box, this._currentFrame);
      const startBbox = ev.bbox ?? fallbackVisibleBbox(box, this._currentFrame);
      if (!startBbox) {
        this._render();
        return;
      }
      this._capturePointer(event.pointerId);
      this._drag = {
        mode: 'move',
        pointerId: event.pointerId,
        boxId: box.id,
        startPt: pt,
        origBbox: startBbox,
        moved: false,
      };
      this._render();
      return;
    }

    // Drag-create on empty surface
    if (this._readOnly || this._boxes.length >= MAX_VISUAL_BOXES) {
      this._selectedId = null;
      this._render();
      return;
    }
    this._capturePointer(event.pointerId);
    const draftEl = document.createElement('div');
    draftEl.className = `h3csa-draft ${this._draftIntent === 'keep' ? 'h3csa-intent-keep' : 'h3csa-intent-change'}`;
    draftEl.style.left = `${pt.x * 100}%`;
    draftEl.style.top = `${pt.y * 100}%`;
    draftEl.style.width = '0%';
    draftEl.style.height = '0%';
    this._draftEl = draftEl;
    this._drag = {
      mode: 'create',
      pointerId: event.pointerId,
      startPt: pt,
      currentPt: pt,
    };
    this._surface.append(draftEl);
  }

  _onSurfacePointerMove(event) {
    if (!this._drag) return;
    if (this._drag.pointerId != null && event.pointerId != null && this._drag.pointerId !== event.pointerId) return;
    const pt = this._pointNorm(event);

    if (this._drag.mode === 'create') {
      this._drag.currentPt = pt;
      const x = Math.min(this._drag.startPt.x, pt.x);
      const y = Math.min(this._drag.startPt.y, pt.y);
      const w = Math.abs(pt.x - this._drag.startPt.x);
      const h = Math.abs(pt.y - this._drag.startPt.y);
      if (this._draftEl) {
        this._draftEl.style.left = `${x * 100}%`;
        this._draftEl.style.top = `${y * 100}%`;
        this._draftEl.style.width = `${w * 100}%`;
        this._draftEl.style.height = `${h * 100}%`;
      }
      return;
    }

    const dx = pt.x - this._drag.startPt.x;
    const dy = pt.y - this._drag.startPt.y;
    if (!this._drag.moved && Math.abs(dx) < 1e-4 && Math.abs(dy) < 1e-4) return;
    this._drag.moved = true;

    const idx = this._boxes.findIndex((b) => b.id === this._drag.boxId);
    if (idx < 0) return;

    let nextBbox;
    if (this._drag.mode === 'move') {
      const [ox, oy, ow, oh] = this._drag.origBbox;
      nextBbox = clampBbox([
        Math.max(0, Math.min(1 - ow, ox + dx)),
        Math.max(0, Math.min(1 - oh, oy + dy)),
        ow,
        oh,
      ]);
    } else {
      nextBbox = resizeBbox(this._drag.origBbox, this._drag.handle, dx, dy);
    }

    if (nextBbox) {
      this._boxes[idx] = upsertBoxKeyframe(this._boxes[idx], this._currentFrame, {
        bbox: nextBbox,
        visible: true,
      });
      this._render();
    }
  }

  _onSurfacePointerUp(event) {
    if (!this._drag) return;
    if (this._drag.pointerId != null && event.pointerId != null && this._drag.pointerId !== event.pointerId) return;
    const drag = this._drag;
    this._drag = null;
    this._releasePointer(drag.pointerId);

    if (drag.mode === 'create') {
      if (this._draftEl) {
        this._draftEl.remove();
        this._draftEl = null;
      }
      if (event.type === 'pointercancel') return;
      const endPt = this._pointNorm(event);
      const rawW = Math.abs(endPt.x - drag.startPt.x);
      const rawH = Math.abs(endPt.y - drag.startPt.y);
      if (rawW < MIN_BOX_SIZE && rawH < MIN_BOX_SIZE) {
        this._selectedId = null;
        this._render();
        return;
      }
      const id = nextFreeBoxId(this._boxes);
      if (id == null) return;
      const bbox = clampBbox([
        Math.min(drag.startPt.x, endPt.x),
        Math.min(drag.startPt.y, endPt.y),
        Math.max(MIN_BOX_SIZE, rawW),
        Math.max(MIN_BOX_SIZE, rawH),
      ]);
      if (!bbox) return;
      this._boxes.push({
        id,
        intent: this._draftIntent,
        note: '',
        keyframes: [{ frame: this._currentFrame, bbox, visible: true }],
      });
      this._selectedId = id;
      this._overlay?.focus?.({ preventScroll: true });
      this._emitChange();
      return;
    }

    if (drag.moved) {
      this._onChange?.(structuredClone(this._boxes));
    }
  }

  _nudgeSelected(dx, dy) {
    const selected = this._selectedBox();
    if (!selected || this._readOnly) return false;
    const ev = evaluateBoxAtFrame(selected, this._currentFrame);
    if (!ev.visible || !ev.bbox) return false;
    const [x, y, w, h] = ev.bbox;
    const nextBbox = clampBbox([
      Math.max(0, Math.min(1 - w, x + dx)),
      Math.max(0, Math.min(1 - h, y + dy)),
      w,
      h,
    ]);
    if (!nextBbox) return false;
    const idx = this._boxes.findIndex((b) => b.id === selected.id);
    if (idx < 0) return false;
    this._boxes[idx] = upsertBoxKeyframe(selected, this._currentFrame, {
      bbox: nextBbox,
      visible: true,
    });
    this._emitChange();
    return true;
  }

  _onOverlayKeyDown(event) {
    if (!this._open) return;
    if (event.key === 'Escape') {
      event.preventDefault?.();
      event.stopPropagation?.();
      this.close();
      return;
    }
    if (isTextInputTarget(event.target) || isTextInputTarget(document?.activeElement)) return;

    if (event.key === 'Delete' || event.key === 'Backspace') {
      if (this._selectedId != null && !this._readOnly) {
        event.preventDefault?.();
        event.stopPropagation?.();
        this._deleteSelectedBox();
      }
      return;
    }

    if (event.key === 'ArrowLeft') {
      if (this._nudgeSelected(-NUDGE_STEP, 0)) {
        event.preventDefault?.();
        event.stopPropagation?.();
      }
    } else if (event.key === 'ArrowRight') {
      if (this._nudgeSelected(NUDGE_STEP, 0)) {
        event.preventDefault?.();
        event.stopPropagation?.();
      }
    } else if (event.key === 'ArrowUp') {
      if (this._nudgeSelected(0, -NUDGE_STEP)) {
        event.preventDefault?.();
        event.stopPropagation?.();
      }
    } else if (event.key === 'ArrowDown') {
      if (this._nudgeSelected(0, NUDGE_STEP)) {
        event.preventDefault?.();
        event.stopPropagation?.();
      }
    }
  }

  _onDocumentKeyDown(event) {
    if (!this._open || event.defaultPrevented) return;
    if (event.key === 'Escape') {
      event.preventDefault?.();
      this.close();
      return;
    }
    if (isTextInputTarget(event.target) || isTextInputTarget(document?.activeElement)) return;
    if ((event.key === 'Delete' || event.key === 'Backspace') && this._selectedId != null && !this._readOnly) {
      const active = document?.activeElement;
      if (!active || active === document.body || this._overlay?.contains?.(active)) {
        event.preventDefault?.();
        this._deleteSelectedBox();
      }
    }
  }
}
