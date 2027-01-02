// Pro NLE Match-Frame & 1-Click Playhead Continuity Frame Capture ("Grab to Pictures / Cast / Next Clip Guide / Fix Frame").
// Zero ComfyUI imports: pure DOM + timeline/tracks/shot-preview helpers so it runs cleanly in both browsers and Node tests.
import { ensureThemeStyle } from './h3c_theme.mjs?v=51de5e61ad5a';
import { createModalFocusManager } from './h3c_focus_trap.mjs?v=b350e23a78be';
import {
  formatShortcutHint,
  isEditableTarget,
  loadShortcutPrefs,
  matchesActionShortcut,
  normalizeShortcutMode,
  resolvePrefsInput,
} from './h3c_shortcuts.mjs?v=6b69e91a8cf8';
import * as model from './h3c_timeline_model.mjs?v=8c63eb7e0297';
import * as tracks from './h3c_tracks.mjs?v=b260649e5924';
import { addPictures, removePicture } from './h3c_pictures.mjs?v=130d46306e48';
import { picturesAt, withLook, withLookPicture, withPin } from './h3c_cast.mjs?v=d5adc2a3119b';
import { applyFrameGuide, frameTargets } from './h3c_shot_preview.mjs?v=8c63eb7e0297';
import { acceptSceneAnchor } from './h3c_still_scene.mjs?v=0906bb5de9d7';
import { decorateIcon, icon } from './h3c_icons.mjs?v=614983894ecd';
import { setText } from './h3c_dom.mjs?v=59dbfd6fe908';
import { commitWithUndoToast, isEditorReadOnly } from './h3c_history.mjs?v=a95ce4ce3274';

export const STYLE_ID = 'h3c-frame-capture-style';
const FPS = model.FPS || 24;

const CSS = `
.h3cfc-popover {
  position: fixed; z-index: 40; width: min(352px, calc(100vw - 16px));
  max-height: min(560px, calc(100vh - 16px)); overflow-y: auto;
  display: flex; flex-direction: column; gap: 8px; padding: 10px;
  background: var(--h3c-surface); color: var(--h3c-text); border: 1px solid var(--h3c-border-strong); border-radius: 8px;
  box-shadow: var(--h3c-shadow-popover);
  font: 12px/1.4 system-ui, -apple-system, sans-serif; box-sizing: border-box;
}
.h3cfc-popover * { box-sizing: border-box; }
.h3cfc-popover[hidden], .h3cfc-popover [hidden] { display: none !important; }
.h3cfc-head {
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
  padding-bottom: 6px; border-bottom: 1px solid var(--h3c-border);
}
.h3cfc-title {
  display: inline-flex; align-items: center; gap: 6px;
  font-size: 12px; font-weight: 600; color: var(--h3c-text-strong); min-width: 0;
}
.h3cfc-title svg { width: 15px; height: 15px; color: var(--h3c-focus-color); flex: 0 0 15px; }
.h3cfc-close {
  display: inline-flex; align-items: center; justify-content: center;
  width: var(--h3c-target-min, 24px); height: var(--h3c-target-min, 24px);
  min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); padding: 0;
  border: 1px solid transparent; border-radius: 5px; background: transparent;
  color: var(--h3c-text-muted); cursor: pointer;
}
.h3cfc-close:hover:not(:disabled) { background: var(--h3b-hover); color: var(--h3c-text-strong); }
.h3cfc-close svg { width: 14px; height: 14px; }
.h3cfc-target {
  display: flex; flex-direction: column; gap: 2px; padding: 6px 8px;
  border-radius: var(--h3c-control-radius); background: var(--h3c-surface-recessed); border: 1px solid var(--h3c-border);
}
.h3cfc-target-main {
  font-weight: 600; color: var(--h3c-accent-text); font-variant-numeric: tabular-nums;
}
.h3cfc-target-sub {
  font-size: 11px; color: var(--h3c-text-muted); font-variant-numeric: tabular-nums;
}
.h3cfc-group {
  display: flex; flex-direction: column; gap: 5px;
}
.h3cfc-group + .h3cfc-group {
  padding-top: 7px; border-top: 1px solid var(--h3c-border);
}
.h3cfc-label {
  font-size: 11px; font-weight: 600; color: var(--h3c-text-muted); letter-spacing: 0.01em;
}
.h3cfc-btn {
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
  width: 100%; min-height: 30px; padding: 5px 9px;
  border: 1px solid var(--h3b-line); border-radius: var(--h3c-control-radius); background: var(--h3b-bg);
  color: var(--h3b-text); font: 500 12px/1.3 system-ui, sans-serif; text-align: left; cursor: pointer;
  transition: background-color 0.12s, border-color 0.12s;
}
.h3cfc-btn:hover:not(:disabled) { background: var(--h3b-hover); border-color: var(--h3b-hover-line); color: var(--h3c-text-strong); }
.h3cfc-btn:focus-visible, .h3cfc-select:focus-visible, .h3cfc-close:focus-visible {
  outline: var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset);
}
.h3cfc-btn:disabled { opacity: 0.45; cursor: default; }
.h3cfc-btn-primary {
  background: var(--h3b-accent); border-color: var(--h3b-accent-line); color: var(--h3c-text-on-accent);
}
.h3cfc-btn-primary:hover:not(:disabled) { background: var(--h3b-accent-hover); border-color: var(--h3b-accent-hover-line); }
.h3cfc-btn-left {
  display: inline-flex; align-items: center; gap: 7px; min-width: 0;
}
.h3cfc-btn-left svg { width: 15px; height: 15px; flex: 0 0 15px; color: var(--h3c-accent-muted); }
.h3cfc-kbd {
  flex: 0 0 auto; padding: 1px 5px; border-radius: 4px;
  background: var(--h3c-surface-recessed); border: 1px solid var(--h3c-border-strong); color: var(--h3c-text-muted);
  font: 500 11px/1.3 ui-monospace, SFMono-Regular, Menlo, monospace;
}
.h3cfc-row {
  display: flex; align-items: center; gap: 6px; min-width: 0;
}
.h3cfc-select {
  flex: 1 1 0; min-width: 0; min-height: 28px; padding: 3px 6px;
  border: 1px solid var(--h3c-border-control); border-radius: 5px; background: var(--h3c-surface-recessed);
  color: var(--h3c-text); font: 12px/1.3 system-ui, sans-serif; color-scheme: dark;
}
.h3cfc-status {
  margin: 0; padding: 6px 8px; border-radius: var(--h3c-control-radius);
  background: var(--h3c-success-surface); border: 1px solid var(--h3c-success-border); color: var(--h3c-success-text);
  font-size: 11.5px; line-height: 1.35; overflow-wrap: anywhere;
}
.h3cfc-status.is-busy {
  background: var(--h3c-accent-surface); border-color: var(--h3b-pressed-line); color: var(--h3c-accent-text);
}
.h3cfc-status.is-error {
  background: var(--h3c-danger-surface); border-color: var(--h3c-danger-surface-border); color: var(--h3c-danger-text);
}
`;

export function injectFrameCaptureStyle() {
  ensureThemeStyle();
  if (typeof document === 'undefined' || !document.head || document.getElementById?.(STYLE_ID)) return;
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

function clamp(value, min, max) {
  return Math.max(min, Math.min(max, value));
}

function pad2(n) {
  return String(Math.max(0, Math.floor(n))).padStart(2, '0');
}

function formatShortTimecode(frame, fps = FPS) {
  if (!Number.isFinite(frame)) return 'f--';
  const f = Math.max(0, Math.round(frame));
  const rate = Number.isFinite(fps) && fps > 0 ? fps : FPS;
  const totalSec = Math.floor(f / rate);
  return `${pad2(Math.floor(totalSec / 60))}:${pad2(totalSec % 60)}.${pad2(f % rate)} · f${f}`;
}

function isEditableNode(node) {
  let cur = node;
  while (cur && typeof cur === 'object') {
    const tag = String(cur.tagName || '').toUpperCase();
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true;
    if (cur.isContentEditable === true) return true;
    const ce = typeof cur.getAttribute === 'function' ? cur.getAttribute('contenteditable') : null;
    if (ce != null && String(ce).toLowerCase() !== 'false') return true;
    cur = cur.parentNode;
  }
  return false;
}

function hasHiddenAncestor(node) {
  for (let cur = node; cur && typeof cur === 'object'; cur = cur.parentNode) {
    if (cur.hidden === true) return true;
  }
  return false;
}

function findAncestorByClass(node, className) {
  for (let cur = node; cur && typeof cur === 'object'; cur = cur.parentNode) {
    if (cur.classList?.contains?.(className)) return cur;
  }
  return null;
}

function findDescendant(root, predicate) {
  if (!root || typeof root !== 'object') return null;
  if (predicate(root)) return root;
  const children = root.children ?? root.childNodes ?? [];
  for (const child of children) {
    if (!child || child.nodeType === 3) continue;
    const hit = findDescendant(child, predicate);
    if (hit) return hit;
  }
  return null;
}

// ============================================================================
// Non-invasive DOM -> TimelineEditor / SequencePlayer WeakMap Registries
// ============================================================================

const editorByNode = new WeakMap();
const sequencePlayerByRoot = new WeakMap();
const sequenceControllerByPlayer = new WeakMap();
const studioShortcutBound = new WeakSet();
let latestRegisteredEditor = null;

export function registerEditorForCapture(editor) {
  if (!editor || typeof editor !== 'object') return;
  latestRegisteredEditor = editor;
  const candidates = [
    editor.root,
    editor.laneEl,
    editor.trackEl,
    editor.panelEl,
    editor.previewsEl,
    editor.frameImages?.root,
    editor.frameImages?.preparation?.root,
  ];
  for (const node of candidates) {
    if (node && typeof node === 'object') editorByNode.set(node, editor);
  }
}

export function resolveEditorFromNode(node) {
  if (!node || typeof node !== 'object') return latestRegisteredEditor;
  for (let cur = node; cur && typeof cur === 'object'; cur = cur.parentNode) {
    if (editorByNode.has(cur)) return editorByNode.get(cur);
    const siblings = cur.children ?? cur.childNodes ?? [];
    for (const sib of siblings) {
      if (sib && typeof sib === 'object' && editorByNode.has(sib)) return editorByNode.get(sib);
    }
  }
  const studioRoot = findAncestorByClass(node, 'h3cx-studio');
  if (studioRoot) {
    const foundNode = findDescendant(studioRoot, (n) => editorByNode.has(n));
    if (foundNode) return editorByNode.get(foundNode);
  }
  return latestRegisteredEditor;
}

export function registerSequencePlayer(player) {
  if (!player?.root) return;
  sequencePlayerByRoot.set(player.root, player);
}

export function resolveSequencePlayerFromNode(node) {
  if (!node || typeof node !== 'object') return null;
  if (sequencePlayerByRoot.has(node)) return sequencePlayerByRoot.get(node);
  for (let cur = node; cur && typeof cur === 'object'; cur = cur.parentNode) {
    if (sequencePlayerByRoot.has(cur)) return sequencePlayerByRoot.get(cur);
  }
  return null;
}

// ============================================================================
// Pure NLE Match-Frame & Sequence Clock Engine (`resolveSequenceMatchFrame`)
// ============================================================================

function extractStatusBox(status, box, boxIndex) {
  const list = Array.isArray(status?.boxes) ? status.boxes : null;
  if (!list || !box) return null;
  const byId = list.find((entry) => entry && typeof entry === 'object' && entry.id === box.id);
  if (byId) return byId;
  const pos = list[boxIndex];
  return pos && (!pos.id || pos.id === box.id) ? pos : null;
}

function isStatusBoxRendered(entry) {
  if (!entry || typeof entry !== 'object' || entry.status === 'missing') return false;
  const stackFile = entry.stack?.file ?? (entry.stack?.filename ? entry.stack : null);
  const videoFile = entry.video?.file ?? (entry.video?.filename ? entry.video : null);
  return Boolean(stackFile || videoFile);
}

function isStatusBridgeRendered(entry) {
  if (!entry || typeof entry !== 'object') return false;
  if (entry.status !== 'done' || entry.edge_stale === true) return false;
  return Boolean(entry.video?.file ?? (entry.video?.filename ? entry.video : null));
}

function patchStatusInBox(status, statusBox, patchId) {
  if (!patchId) return null;
  const list = statusBox?.patches ?? status?.patches;
  if (!list) return null;
  if (Array.isArray(list)) return list.find((item) => item?.id === patchId) ?? null;
  if (typeof list === 'object') return list[patchId] ?? null;
  return null;
}

function isPatchStaleInStatus(patch, status, statusBox) {
  if (!patch || !model.isAiPatch(patch)) return false;
  const pStatus = patchStatusInBox(status, statusBox, patch.id);
  if (!pStatus) return false;
  if (pStatus.stale === true || pStatus.status === 'stale') return true;
  const activeBase = pStatus.active_base_take || statusBox?.created || statusBox?.video?.file?.v || null;
  if (pStatus.base_take && activeBase && pStatus.base_take !== activeBase) return true;
  return false;
}

/**
 * Resolve all non-bypassed, non-stale patches on `box` covering raw clip-local frame `sourceFrame`.
 * Topmost visual patch (`ai_chunk`, `keyframe_chunk`, `take`) takes precedence over `audio_patch`.
 */
export function resolveActivePatchesAtFrame(box, sourceFrame, { status = null, statusBox = null } = {}) {
  if (!box || !Number.isInteger(sourceFrame)) return { primaryPatch: null, activePatches: [] };
  const patches = Array.isArray(box.patches) ? box.patches : [];
  const activePatches = patches.filter((p) => {
    if (!p || p.bypass === true) return false;
    if (!Number.isInteger(p.in_frame) || !Number.isInteger(p.out_frame)) return false;
    if (sourceFrame < p.in_frame || sourceFrame >= p.out_frame) return false;
    if (status && isPatchStaleInStatus(p, status, statusBox)) return false;
    return true;
  });
  if (!activePatches.length) return { primaryPatch: null, activePatches: [] };
  let primaryPatch = null;
  for (let i = activePatches.length - 1; i >= 0; i -= 1) {
    const p = activePatches[i];
    if ((p.kind ?? 'ai_chunk') !== 'audio_patch') {
      primaryPatch = p;
      break;
    }
  }
  if (!primaryPatch) primaryPatch = activePatches[activePatches.length - 1];
  return { primaryPatch, activePatches };
}

function buildClipOrPatchMatch({
  state,
  status,
  boxIndex,
  sourceFrame,
  visibleFrame,
  timelineFrame,
  outputFrame,
  view,
}) {
  const box = state.boxes[boxIndex];
  const statusBox = extractStatusBox(status, box, boxIndex);
  const { primaryPatch, activePatches } = resolveActivePatchesAtFrame(box, sourceFrame, { status, statusBox });
  const base = {
    boxId: box.id,
    boxIndex,
    clipNumber: boxIndex + 1,
    box,
    sourceFrame,
    localFrame: sourceFrame,
    visibleFrame,
    timelineFrame,
    outputFrame,
    view,
    activePatches,
  };
  if (primaryPatch) {
    return {
      ...base,
      kind: 'patch',
      patchId: primaryPatch.id,
      patchKind: primaryPatch.kind ?? 'ai_chunk',
      patch: primaryPatch,
      patchFrame: sourceFrame - primaryPatch.in_frame,
    };
  }
  return {
    ...base,
    kind: 'clip',
    patchId: null,
    patchKind: null,
    patch: null,
    patchFrame: null,
  };
}

function buildSequenceSegmentsForMatch(state, status, { clipToRenderedPrefix = true } = {}) {
  const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
  const durationFn = (_box, index) => model.visibleFrames(state, index);
  const trackIndex = tracks.buildIndex(state, durationFn);
  const rawSpans = tracks.visibleSpans(state, trackIndex);
  const hasStatusBoxes = clipToRenderedPrefix && Array.isArray(status?.boxes) && status.boxes.length > 0;

  const prefixSpans = [];
  const coveredBoxIds = new Set();
  let stoppedEarly = false;

  for (const span of rawSpans) {
    if (span.end <= span.start) continue;
    if (span.id == null) {
      prefixSpans.push({ kind: 'gap', start: span.start, end: span.end, boxId: null });
      continue;
    }
    const bIdx = trackIndex.indexById.get(span.id);
    const bObj = bIdx != null ? boxes[bIdx] : null;
    if (hasStatusBoxes && !isStatusBoxRendered(extractStatusBox(status, bObj, bIdx))) {
      stoppedEarly = true;
      break;
    }
    coveredBoxIds.add(span.id);
    prefixSpans.push({ kind: 'box', start: span.start, end: span.end, boxId: span.id });
  }
  if (stoppedEarly) {
    while (prefixSpans.length && prefixSpans[prefixSpans.length - 1].kind === 'gap') {
      prefixSpans.pop();
    }
  }
  if (!prefixSpans.length || !coveredBoxIds.size) {
    // Fallback to full authored geometry when nothing is rendered yet so timeline playhead Match Frame still resolves.
    prefixSpans.length = 0;
    coveredBoxIds.clear();
    stoppedEarly = false;
    for (const span of rawSpans) {
      if (span.end <= span.start) continue;
      if (span.id == null) {
        prefixSpans.push({ kind: 'gap', start: span.start, end: span.end, boxId: null });
      } else {
        coveredBoxIds.add(span.id);
        prefixSpans.push({ kind: 'box', start: span.start, end: span.end, boxId: span.id });
      }
    }
  }
  if (!prefixSpans.length) return { trackIndex, pieces: [], totalOutputFrames: 0 };

  const prefixTimelineEnd = prefixSpans[prefixSpans.length - 1].end;
  const bridgeStatusByBoxId = new Map();
  const hasBridgeStatus = Array.isArray(status?.bridges);
  for (const item of hasBridgeStatus ? status.bridges : []) {
    if (item && typeof item === 'object' && item.box) bridgeStatusByBoxId.set(item.box, item);
  }

  const insertBridges = [];
  const editBridges = [];

  for (const bridge of Array.isArray(state.bridges) ? state.bridges : []) {
    if (!bridge || !bridge.before || bridge.bypass === true) continue;
    const bMode = bridge.mode ?? 'insert';
    if (bMode === 'replace') continue;
    const targetIdx = trackIndex.indexById.get(bridge.before);
    if (targetIdx == null) continue;
    const seamFrame = trackIndex.startById.get(bridge.before);
    const bStatus = bridgeStatusByBoxId.get(bridge.before);
    const bridgeReady = status == null || !hasBridgeStatus ? true : isStatusBridgeRendered(bStatus);

    if (bMode === 'edit') {
      const prevIdx = tracks.previousIndex(state, targetIdx, true, trackIndex);
      if (prevIdx == null) continue;
      const prevId = boxes[prevIdx].id;
      if (!coveredBoxIds.has(prevId) || !coveredBoxIds.has(bridge.before)) continue;
      if (!bridgeReady) continue;
      const left = Math.max(0, Math.round(Number(bridge.left) || 0));
      const right = Math.max(0, Math.round(Number(bridge.right) || 0));
      if (left + right <= 0) continue;
      const prevP = trackIndex.placementById.get(prevId);
      const afterP = trackIndex.placementById.get(bridge.before);
      if (!prevP || !afterP || (prevP.end - prevP.start) < left || (afterP.end - afterP.start) < right) continue;
      editBridges.push({
        bridge,
        beforeId: prevId,
        beforeIndex: prevIdx,
        afterId: bridge.before,
        afterIndex: targetIdx,
        seamFrame,
        ebStart: seamFrame - left,
        ebEnd: seamFrame + right,
        left,
        right,
        totalFrames: left + right,
      });
    } else {
      if (!coveredBoxIds.has(bridge.before) || seamFrame > prefixTimelineEnd) continue;
      const frames = Number.isFinite(Number(bridge.frames)) && Number(bridge.frames) > 0
        ? Math.round(Number(bridge.frames))
        : Math.round(Number(bStatus?.video?.frames) || 0);
      if (!bridgeReady || frames <= 0) continue;
      const prevIdx = tracks.previousIndex(state, targetIdx, false, trackIndex);
      insertBridges.push({
        bridge,
        bridgeMode: bMode,
        boxId: bridge.before,
        boxIndex: targetIdx,
        prevIndex: prevIdx,
        seamFrame,
        frames,
      });
    }
  }
  insertBridges.sort((a, b) => a.seamFrame - b.seamFrame || a.boxIndex - b.boxIndex);

  const splicedPieces = [];
  for (const span of prefixSpans) {
    if (span.kind !== 'box' || !editBridges.length) {
      splicedPieces.push(span);
      continue;
    }
    const matching = editBridges
      .filter((eb) => (eb.beforeId === span.boxId || eb.afterId === span.boxId)
        && eb.ebStart < span.end && eb.ebEnd > span.start)
      .sort((a, b) => a.ebStart - b.ebStart);
    if (!matching.length) {
      splicedPieces.push(span);
      continue;
    }
    let cursor = span.start;
    for (const eb of matching) {
      const ovStart = Math.max(cursor, eb.ebStart);
      const ovEnd = Math.min(span.end, eb.ebEnd);
      if (ovStart > cursor) {
        splicedPieces.push({ kind: 'box', start: cursor, end: ovStart, boxId: span.boxId });
      }
      if (ovEnd > ovStart) {
        splicedPieces.push({
          kind: 'edit_bridge',
          start: ovStart,
          end: ovEnd,
          sourceStartFrames: ovStart - eb.ebStart,
          eb,
        });
        cursor = ovEnd;
      }
    }
    if (cursor < span.end) {
      splicedPieces.push({ kind: 'box', start: cursor, end: span.end, boxId: span.boxId });
    }
  }

  const mergedPieces = [];
  for (const piece of splicedPieces) {
    const prev = mergedPieces.length ? mergedPieces[mergedPieces.length - 1] : null;
    if (prev && prev.kind === 'edit_bridge' && piece.kind === 'edit_bridge'
      && prev.eb === piece.eb && prev.end === piece.start
      && prev.sourceStartFrames + (prev.end - prev.start) === piece.sourceStartFrames) {
      prev.end = piece.end;
    } else {
      mergedPieces.push({ ...piece });
    }
  }

  const orderedPieces = [];
  let bridgeCursor = 0;
  for (const piece of mergedPieces) {
    while (bridgeCursor < insertBridges.length && insertBridges[bridgeCursor].seamFrame <= piece.start) {
      orderedPieces.push({ kind: 'insert_bridge', ib: insertBridges[bridgeCursor++] });
    }
    let cur = piece;
    while (bridgeCursor < insertBridges.length && insertBridges[bridgeCursor].seamFrame < cur.end) {
      const ib = insertBridges[bridgeCursor++];
      const splitAt = ib.seamFrame;
      if (splitAt > cur.start) orderedPieces.push({ ...cur, end: splitAt });
      orderedPieces.push({ kind: 'insert_bridge', ib });
      const delta = splitAt - cur.start;
      cur = cur.kind === 'edit_bridge'
        ? { ...cur, start: splitAt, sourceStartFrames: cur.sourceStartFrames + delta }
        : { ...cur, start: splitAt };
    }
    if (cur.end > cur.start) orderedPieces.push(cur);
  }

  const pieces = [];
  let outCursor = 0;
  for (const piece of orderedPieces) {
    if (piece.kind === 'insert_bridge') {
      const frames = piece.ib.frames;
      pieces.push({
        kind: 'insert_bridge',
        outputStart: outCursor,
        outputEnd: outCursor + frames,
        frames,
        timelineStart: piece.ib.seamFrame,
        movesTimeline: false,
        ib: piece.ib,
      });
      outCursor += frames;
    } else if (piece.kind === 'edit_bridge') {
      const frames = piece.end - piece.start;
      pieces.push({
        kind: 'edit_bridge',
        outputStart: outCursor,
        outputEnd: outCursor + frames,
        frames,
        timelineStart: piece.start,
        movesTimeline: true,
        sourceStartFrames: piece.sourceStartFrames,
        eb: piece.eb,
      });
      outCursor += frames;
    } else if (piece.kind === 'box') {
      const frames = piece.end - piece.start;
      pieces.push({
        kind: 'box',
        outputStart: outCursor,
        outputEnd: outCursor + frames,
        frames,
        timelineStart: piece.start,
        movesTimeline: true,
        boxId: piece.boxId,
      });
      outCursor += frames;
    } else {
      const frames = piece.end - piece.start;
      pieces.push({
        kind: 'gap',
        outputStart: outCursor,
        outputEnd: outCursor + frames,
        frames,
        timelineStart: piece.start,
        movesTimeline: true,
      });
      outCursor += frames;
    }
  }

  if (!stoppedEarly && pieces.length > 0 && model.isLoopTrimActive(state, trackIndex)) {
    const last = pieces[pieces.length - 1];
    if (last.movesTimeline) {
      if (last.frames > 1) {
        last.frames -= 1;
        last.outputEnd -= 1;
        outCursor -= 1;
      } else if (pieces.length > 1 && last.frames === 1) {
        pieces.pop();
        outCursor -= 1;
      }
    }
  }

  return { trackIndex, pieces, totalOutputFrames: outCursor };
}

/**
 * Frame-Accurate NLE Match Frame resolver.
 * Maps sequence playback position (`outputTimeSec` / `outputFrame` / `timelineFrame`) or single-clip/bridge preview
 * back through trims, multi-track cutaways & overlap_switches, inserted & zero-time edit bridges, loop trim, and active patches.
 */
export function resolveSequenceMatchFrame(state, {
  status = null,
  playlist = null,
  outputTimeSec = null,
  outputFrame = null,
  timelineFrame = null,
  view = 'full',
  activeBoxId = null,
  activeBridgeBeforeId = null,
  stacked = false,
  clipToRenderedPrefix = undefined,
  fps = FPS,
} = {}) {
  const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
  if (!boxes.length) return null;
  const rate = Number.isFinite(fps) && fps > 0 ? fps : FPS;
  const durationFn = (_box, index) => model.visibleFrames(state, index);
  const trackIndex = tracks.buildIndex(state, durationFn);

  // 1. Single-bridge preview (`view === 'bridge'`)
  if (view === 'bridge') {
    const beforeId = activeBridgeBeforeId ?? activeBoxId;
    const bridge = (state.bridges ?? []).find((b) => b && b.before === beforeId) ?? null;
    const boxIndex = beforeId ? (trackIndex.indexById.get(beforeId) ?? -1) : -1;
    if (bridge && boxIndex >= 0) {
      const bMode = bridge.mode ?? 'insert';
      const seamFrame = trackIndex.startById.get(beforeId) ?? 0;
      const bStatus = Array.isArray(status?.bridges) ? status.bridges.find((s) => s?.box === beforeId) : null;
      const totalBridgeFrames = bMode === 'edit'
        ? Math.max(1, Math.round((Number(bridge.left) || 0) + (Number(bridge.right) || 0)))
        : Math.max(1, Math.round(Number(bridge.frames ?? bStatus?.video?.frames) || 1));
      const rawBridgeFrame = Number.isFinite(outputFrame)
        ? Math.round(outputFrame)
        : Number.isFinite(outputTimeSec)
          ? Math.floor(Math.max(0, outputTimeSec) * rate + 1e-6)
          : Number.isFinite(timelineFrame) && bMode === 'edit'
            ? Math.round(timelineFrame - (seamFrame - (Number(bridge.left) || 0)))
            : 0;
      const bridgeFrame = clamp(rawBridgeFrame, 0, totalBridgeFrames - 1);
      const tf = bMode === 'edit'
        ? Math.max(0, seamFrame - (Number(bridge.left) || 0) + bridgeFrame)
        : seamFrame;
      const prevIdx = tracks.previousIndex(state, boxIndex, bMode === 'edit', trackIndex);
      let underlyingBoxIndex = boxIndex;
      let underlyingVisibleOffset = 0;
      if (bMode === 'edit' && prevIdx != null) {
        const left = Math.max(0, Math.round(Number(bridge.left) || 0));
        if (bridgeFrame < left) {
          underlyingBoxIndex = prevIdx;
          const prevBox = boxes[prevIdx];
          const prevPlacement = trackIndex.placementById.get(prevBox.id);
          const prevVis = prevPlacement ? prevPlacement.end - prevPlacement.start : model.visibleFrames(state, prevIdx);
          underlyingVisibleOffset = Math.max(0, prevVis - left + bridgeFrame);
        } else {
          underlyingBoxIndex = boxIndex;
          underlyingVisibleOffset = Math.max(0, bridgeFrame - left);
        }
      } else if (prevIdx != null && bridgeFrame < Math.floor(totalBridgeFrames / 2)) {
        underlyingBoxIndex = prevIdx;
        const prevVis = model.visibleFrames(state, prevIdx);
        underlyingVisibleOffset = Math.max(0, prevVis - 1);
      }
      const underlyingClipFrame = model.projectClipFrame(state, underlyingBoxIndex, {
        visibleOffset: underlyingVisibleOffset,
        stacked: true,
      }).sourceFrame;
      return {
        kind: 'bridge',
        bridgeBeforeId: beforeId,
        bridgeMode: bMode,
        bridge,
        boxId: beforeId,
        boxIndex,
        clipNumber: boxIndex + 1,
        sourceFrame: bridgeFrame,
        localFrame: bridgeFrame,
        bridgeFrames: totalBridgeFrames,
        timelineFrame: tf,
        outputFrame: bridgeFrame,
        view: 'bridge',
        underlyingBoxId: boxes[underlyingBoxIndex]?.id ?? beforeId,
        underlyingBoxIndex,
        underlyingClipFrame,
      };
    }
  }

  // 2. Single-clip take preview (`view === 'take'` or `'chosen'`)
  if ((view === 'take' || view === 'chosen') && activeBoxId && trackIndex.indexById.has(activeBoxId)) {
    const boxIndex = trackIndex.indexById.get(activeBoxId);
    const placement = trackIndex.placementById.get(activeBoxId);
    const boxStatus = extractStatusBox(status, boxes[boxIndex], boxIndex);
    const stackHeadHandle = stacked
      ? Math.max(0, Math.trunc(Number(boxStatus?.stack?.head_handle_frames) || 0))
      : 0;
    const hasMediaPos = Number.isFinite(outputFrame) || Number.isFinite(outputTimeSec);
    const mediaFrame = Number.isFinite(outputFrame)
      ? Math.max(0, Math.round(outputFrame))
      : (Number.isFinite(outputTimeSec)
        ? Math.max(0, Math.floor(Math.max(0, outputTimeSec) * rate + 1e-6))
        : null);
    const projected = model.projectClipFrame(state, boxIndex, {
      mediaFrame: hasMediaPos ? mediaFrame : null,
      visibleOffset: hasMediaPos
        ? null
        : ((Number.isFinite(timelineFrame) ? Math.round(timelineFrame) : placement.start) - placement.start),
      stacked,
      headHandle: stackHeadHandle,
    });
    const { sourceFrame, visibleFrame } = projected;
    const tf = placement.start + visibleFrame;
    return buildClipOrPatchMatch({
      state,
      status,
      boxIndex,
      sourceFrame,
      visibleFrame,
      timelineFrame: tf,
      outputFrame: projected.outputFrame,
      view,
    });
  }

  // 3. Full Sequence clock mapping (`view === 'full'`)
  const hasExplicitOutput = Number.isFinite(outputFrame) || Number.isFinite(outputTimeSec);
  const useRenderedPrefix = clipToRenderedPrefix !== undefined ? Boolean(clipToRenderedPrefix) : hasExplicitOutput;
  const seq = buildSequenceSegmentsForMatch(state, status, { clipToRenderedPrefix: useRenderedPrefix });
  if (!seq.pieces.length) return null;

  let chosenPiece = null;
  let pieceOffset = 0;
  let resolvedOutFrame = 0;

  if (hasExplicitOutput) {
    const rawOut = Number.isFinite(outputFrame)
      ? Math.round(outputFrame)
      : Math.floor(Math.max(0, outputTimeSec) * rate + 1e-6);
    resolvedOutFrame = clamp(rawOut, 0, Math.max(0, seq.totalOutputFrames - 1));
    chosenPiece = seq.pieces.find((p) => resolvedOutFrame >= p.outputStart && resolvedOutFrame < p.outputEnd)
      ?? seq.pieces[seq.pieces.length - 1];
    pieceOffset = clamp(resolvedOutFrame - chosenPiece.outputStart, 0, Math.max(0, chosenPiece.frames - 1));
  } else {
    const rawTimeline = Number.isFinite(timelineFrame) ? Math.max(0, Math.round(timelineFrame)) : 0;
    // Prefer moving pieces (boxes / edit_bridges / gaps) covering `rawTimeline`.
    chosenPiece = seq.pieces.find((p) => p.movesTimeline && rawTimeline >= p.timelineStart && rawTimeline < p.timelineStart + p.frames) ?? null;
    if (chosenPiece) {
      pieceOffset = clamp(rawTimeline - chosenPiece.timelineStart, 0, Math.max(0, chosenPiece.frames - 1));
      resolvedOutFrame = chosenPiece.outputStart + pieceOffset;
    } else if (playlist?.clock?.length && Number.isFinite(timelineFrame)) {
      const last = seq.pieces[seq.pieces.length - 1];
      chosenPiece = last;
      pieceOffset = Math.max(0, last.frames - 1);
      resolvedOutFrame = last.outputStart + pieceOffset;
    } else {
      const last = seq.pieces[seq.pieces.length - 1];
      chosenPiece = last;
      pieceOffset = Math.max(0, last.frames - 1);
      resolvedOutFrame = last.outputStart + pieceOffset;
    }
  }

  if (chosenPiece.kind === 'insert_bridge') {
    const ib = chosenPiece.ib;
    let underlyingBoxIndex = ib.boxIndex;
    let underlyingVisibleOffset = 0;
    if (ib.prevIndex != null && pieceOffset < Math.floor(ib.frames / 2)) {
      underlyingBoxIndex = ib.prevIndex;
      const prevVis = model.visibleFrames(state, ib.prevIndex);
      underlyingVisibleOffset = Math.max(0, prevVis - 1);
    }
    const underlyingClipFrame = model.projectClipFrame(state, underlyingBoxIndex, {
      visibleOffset: underlyingVisibleOffset,
      stacked: true,
    }).sourceFrame;
    return {
      kind: 'bridge',
      bridgeBeforeId: ib.boxId,
      bridgeMode: ib.bridgeMode,
      bridge: ib.bridge,
      boxId: ib.boxId,
      boxIndex: ib.boxIndex,
      clipNumber: ib.boxIndex + 1,
      sourceFrame: pieceOffset,
      localFrame: pieceOffset,
      bridgeFrames: ib.frames,
      timelineFrame: ib.seamFrame,
      outputFrame: resolvedOutFrame,
      view: 'full',
      underlyingBoxId: boxes[underlyingBoxIndex]?.id ?? ib.boxId,
      underlyingBoxIndex,
      underlyingClipFrame,
    };
  }

  if (chosenPiece.kind === 'edit_bridge') {
    const eb = chosenPiece.eb;
    const bridgeFrame = chosenPiece.sourceStartFrames + pieceOffset;
    const tf = chosenPiece.timelineStart + pieceOffset;
    let underlyingBoxIndex;
    let underlyingVisibleOffset;
    if (tf < eb.seamFrame) {
      underlyingBoxIndex = eb.beforeIndex;
      const prevPlacement = seq.trackIndex.placementById.get(eb.beforeId);
      underlyingVisibleOffset = Math.max(0, tf - (prevPlacement?.start ?? 0));
    } else {
      underlyingBoxIndex = eb.afterIndex;
      const afterPlacement = seq.trackIndex.placementById.get(eb.afterId);
      underlyingVisibleOffset = Math.max(0, tf - (afterPlacement?.start ?? 0));
    }
    const underlyingClipFrame = model.projectClipFrame(state, underlyingBoxIndex, {
      visibleOffset: underlyingVisibleOffset,
      stacked: true,
    }).sourceFrame;
    return {
      kind: 'bridge',
      bridgeBeforeId: eb.afterId,
      bridgeMode: 'edit',
      bridge: eb.bridge,
      boxId: eb.afterId,
      boxIndex: eb.afterIndex,
      clipNumber: eb.afterIndex + 1,
      sourceFrame: bridgeFrame,
      localFrame: bridgeFrame,
      bridgeFrames: eb.totalFrames,
      timelineFrame: tf,
      outputFrame: resolvedOutFrame,
      view: 'full',
      underlyingBoxId: boxes[underlyingBoxIndex]?.id ?? eb.afterId,
      underlyingBoxIndex,
      underlyingClipFrame,
    };
  }

  if (chosenPiece.kind === 'gap') {
    return {
      kind: 'gap',
      boxId: null,
      boxIndex: -1,
      clipNumber: null,
      sourceFrame: null,
      localFrame: null,
      visibleFrame: null,
      timelineFrame: chosenPiece.timelineStart + pieceOffset,
      outputFrame: resolvedOutFrame,
      view: 'full',
      activePatches: [],
    };
  }

  // `chosenPiece.kind === 'box'`
  const boxIndex = seq.trackIndex.indexById.get(chosenPiece.boxId);
  const placement = seq.trackIndex.placementById.get(chosenPiece.boxId);
  const tf = chosenPiece.timelineStart + pieceOffset;
  const { visibleFrame, sourceFrame } = model.projectClipFrame(state, boxIndex, {
    visibleOffset: tf - placement.start,
    stacked: true,
  });

  return buildClipOrPatchMatch({
    state,
    status,
    boxIndex,
    sourceFrame,
    visibleFrame,
    timelineFrame: tf,
    outputFrame: resolvedOutFrame,
    view: 'full',
  });
}

// ============================================================================
// Live Viewer Detection & 5 1-Click Playhead Operations
// ============================================================================

export function detectActiveViewerContext(editor, contextNode = null) {
  const studioRoot = findAncestorByClass(contextNode, 'h3cx-studio')
    ?? findAncestorByClass(editor?.laneEl, 'h3cx-studio')
    ?? findAncestorByClass(editor?.root, 'h3cx-studio');
  const screen = studioRoot ? findDescendant(studioRoot, (n) => n.classList?.contains?.('h3cx-screen')) : null;
  const firstChild = screen?.firstElementChild ?? null;
  const seqPlayer = firstChild ? resolveSequencePlayerFromNode(firstChild) : resolveSequencePlayerFromNode(contextNode);
  if (seqPlayer) {
    return {
      studioRoot,
      screen,
      playerKind: 'sequence',
      sequencePlayer: seqPlayer,
      video: null,
      view: 'full',
      outputTimeSec: Number(seqPlayer.currentTime) || 0,
      playlist: seqPlayer.playlist ?? null,
      activeBoxId: editor?.box?.()?.id ?? null,
      activeBridgeBeforeId: null,
      stacked: false,
      pause: () => seqPlayer.pause?.(),
    };
  }
  const video = screen
    ? findDescendant(screen, (n) => n.tagName === 'VIDEO' && !n.classList?.contains?.('h3cx-live') && !n.classList?.contains?.('h3csp-video'))
    : null;
  if (video) {
    const vView = video.dataset?.view || 'take';
    const vBox = video.dataset?.box || editor?.box?.()?.id || null;
    return {
      studioRoot,
      screen,
      playerKind: 'video',
      sequencePlayer: null,
      video,
      view: vView,
      outputTimeSec: Number(video.currentTime) || 0,
      playlist: null,
      activeBoxId: vBox,
      activeBridgeBeforeId: vView === 'bridge' ? vBox : null,
      stacked: video.dataset?.stacked === '1',
      pause: () => video.pause?.(),
    };
  }
  return {
    studioRoot,
    screen,
    playerKind: 'none',
    sequencePlayer: null,
    video: null,
    view: 'full',
    outputTimeSec: null,
    playlist: null,
    activeBoxId: editor?.box?.()?.id ?? null,
    activeBridgeBeforeId: null,
    stacked: false,
    pause: () => {},
  };
}

export function resolveLivePlayheadMatch(editor, contextNode = null, { fps = FPS } = {}) {
  if (!editor?.state?.boxes?.length) return { match: null, viewer: null };
  const viewer = detectActiveViewerContext(editor, contextNode);
  const playheadFrame = Number.isFinite(editor.playheadFrame) ? editor.playheadFrame : 0;
  const useViewerTime = viewer.playerKind === 'sequence'
    || (viewer.playerKind === 'video' && ['full', 'take', 'chosen', 'bridge'].includes(viewer.view));
  const match = resolveSequenceMatchFrame(editor.state, {
    status: editor.status ?? null,
    playlist: viewer.playlist,
    outputTimeSec: useViewerTime ? viewer.outputTimeSec : null,
    timelineFrame: useViewerTime ? null : playheadFrame,
    view: viewer.view,
    activeBoxId: viewer.activeBoxId,
    activeBridgeBeforeId: viewer.activeBridgeBeforeId,
    stacked: viewer.stacked,
    clipToRenderedPrefix: useViewerTime ? (viewer.playerKind === 'sequence' || !editor.partialVideo) : false,
    fps,
  });
  return { match, viewer };
}

function resolveCaptureClipTarget(state, match) {
  if (!match || match.kind === 'gap') return null;
  if (match.kind === 'bridge') {
    const idx = Number.isInteger(match.underlyingBoxIndex) && match.underlyingBoxIndex >= 0
      ? match.underlyingBoxIndex
      : match.boxIndex;
    const box = state?.boxes?.[idx];
    if (!box) return null;
    const frame = Number.isInteger(match.underlyingClipFrame) ? match.underlyingClipFrame : 0;
    return { boxId: box.id, boxIndex: idx, clipNumber: idx + 1, box, frame };
  }
  const box = state?.boxes?.[match.boxIndex];
  if (!box || !Number.isInteger(match.sourceFrame)) return null;
  return {
    boxId: box.id,
    boxIndex: match.boxIndex,
    clipNumber: match.boxIndex + 1,
    box,
    frame: match.sourceFrame,
  };
}

function assertClipRenderedForCapture(editor, boxIndex, clipNumber) {
  if (!editor) throw new Error('Timeline editor is unavailable.');
  if (typeof editor.isClipRendered === 'function' && editor.status != null && !editor.isClipRendered(boxIndex)) {
    throw new Error(`Render Clip ${clipNumber} first before capturing a frame.`);
  }
}

/**
 * Extracts exact PNG at playhead via `POST /h3c/patches/extract-frame` and verifies/pins it via `POST /h3c/stills/pin`.
 */
export async function extractAndPinPlayheadFrame(editor, match, {
  pin = true,
  fetchImpl = globalThis.fetch,
} = {}) {
  if (!editor?.state?.boxes?.length) throw new Error('Timeline has no clips.');
  const target = resolveCaptureClipTarget(editor.state, match);
  if (!target) throw new Error('Move the playhead onto a clip frame to capture.');
  assertClipRenderedForCapture(editor, target.boxIndex, target.clipNumber);

  const extractPayload = {
    name: editor.host?.sequenceName?.() ?? '',
    timeline: model.serialize(editor.state),
    box: target.boxId,
    frame: target.frame,
  };

  let extracted;
  if (typeof editor.host?.extractPatchFrame === 'function') {
    extracted = await editor.host.extractPatchFrame(extractPayload);
  } else if (typeof fetchImpl === 'function') {
    const resp = await fetchImpl('/h3c/patches/extract-frame', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(extractPayload),
    });
    extracted = await resp.json();
  } else {
    throw new Error('Frame extraction endpoint is unavailable.');
  }
  if (!extracted?.ok || !extracted.file?.filename) {
    throw new Error(extracted?.error || `Could not extract Clip ${target.clipNumber} frame f${target.frame}.`);
  }

  let file = structuredClone(extracted.file);
  let sha256 = extracted.sha256 ?? null;
  if (pin) {
    let pinned = null;
    if (typeof editor.host?.pinGuide === 'function') {
      pinned = await editor.host.pinGuide(file);
    } else if (typeof fetchImpl === 'function') {
      const resp = await fetchImpl('/h3c/stills/pin', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ file }),
      });
      pinned = await resp.json();
      if (!pinned?.ok) throw new Error(pinned?.error || 'Could not pin extracted frame.');
    }
    if (pinned?.file?.filename) file = structuredClone(pinned.file);
    if (pinned?.sha256) sha256 = pinned.sha256;
  }

  return {
    file,
    sha256,
    boxId: target.boxId,
    boxIndex: target.boxIndex,
    clipNumber: target.clipNumber,
    frame: target.frame,
    width: extracted.width ?? null,
    height: extracted.height ?? null,
  };
}

function selectClipOnEditor(editor, boxIndex) {
  if (!editor?.state?.boxes?.[boxIndex]) return null;
  const box = editor.state.boxes[boxIndex];
  if (typeof editor.select === 'function') {
    editor.select(boxIndex);
  } else {
    editor.selected = boxIndex;
    editor.selectionAnchor = boxIndex;
    editor.selectedIds = new Set([box.id]);
    editor.renderTrack?.();
    editor.renderPanel?.();
  }
  return box;
}

/**
 * 1) Match Frame: Jump directly to the exact underlying Clip, Bridge, or Patch at its exact local source frame.
 */
export function executeMatchFrame(editor, match, {
  eventTarget = null,
  fps = FPS,
} = {}) {
  if (!editor || !match || match.kind === 'gap') {
    return { ok: false, reason: match?.kind === 'gap' ? 'gap' : 'no_match' };
  }
  const rate = Number.isFinite(fps) && fps > 0 ? fps : FPS;
  const dispatchNode = eventTarget ?? editor.trackEl ?? editor.laneEl ?? editor.root;
  const viewer = detectActiveViewerContext(editor, dispatchNode);
  viewer.pause?.();

  const emit = (type, detail) => {
    dispatchNode?.dispatchEvent?.(new CustomEvent(type, { bubbles: true, detail }));
  };

  if (match.kind === 'bridge') {
    selectClipOnEditor(editor, match.boxIndex);
    editor.setTab?.('box');
    editor.setPlayhead?.(match.timelineFrame);
    emit('h3c-minimize-expanded', {
      view: 'bridge',
      before: match.bridgeBeforeId,
      box: match.bridgeBeforeId,
      tab: 'box',
      autoplay: false,
    });
    emit('h3c-inspect', { kind: 'clip', box: match.boxId, reveal: true });
    const afterViewer = detectActiveViewerContext(editor, dispatchNode);
    if (afterViewer.video && afterViewer.video.dataset?.view === 'bridge') {
      afterViewer.video.pause?.();
      try { afterViewer.video.currentTime = match.sourceFrame / rate; } catch {}
    }
    return { ok: true, action: 'match_frame', routed: 'bridge', match };
  }

  selectClipOnEditor(editor, match.boxIndex);
  editor.setPlayhead?.(match.timelineFrame);

  if (match.kind === 'patch') {
    emit('h3c-minimize-expanded', { view: 'take', page: 'patch', autoplay: false });
    editor.inspect?.({ kind: 'patch', boxId: match.boxId, patchId: match.patchId });
    emit('h3c-inspect', { kind: 'patch', boxId: match.boxId, patchId: match.patchId, reveal: true });
  } else {
    emit('h3c-minimize-expanded', { view: 'take', autoplay: false });
    editor.inspect?.({ kind: 'clip', box: match.boxId });
    emit('h3c-inspect', { kind: 'clip', box: match.boxId, reveal: true });
  }

  const afterViewer = detectActiveViewerContext(editor, dispatchNode);
  if (afterViewer.video && ['take', 'chosen'].includes(afterViewer.video.dataset?.view)) {
    afterViewer.video.pause?.();
    const boxStatus = afterViewer.stacked
      ? extractStatusBox(editor.status, editor.state?.boxes?.[match.boxIndex], match.boxIndex)
      : null;
    const headHandle = afterViewer.stacked
      ? Math.max(0, Math.trunc(Number(boxStatus?.stack?.head_handle_frames) || 0))
      : 0;
    const targetFrame = afterViewer.stacked ? (headHandle + match.visibleFrame) : match.sourceFrame;
    try { afterViewer.video.currentTime = Math.max(0, targetFrame) / rate; } catch {}
  } else {
    emit('h3c-seek', { frame: match.timelineFrame });
  }
  editor.setPlayhead?.(match.timelineFrame);

  return {
    ok: true,
    action: 'match_frame',
    routed: match.kind === 'patch' ? 'patch' : 'clip',
    match,
  };
}

/**
 * 2) Grab Frame to Project Pictures (`@imageN`).
 */
export async function grabFrameToPictures(editor, match, {
  title = '',
  fetchImpl = globalThis.fetch,
} = {}) {
  if (!editor || isEditorReadOnly(editor)) throw new Error('Timeline is currently read-only.');
  const captured = await extractAndPinPlayheadFrame(editor, match, { pin: true, fetchImpl });
  const autoTitle = String(title || '').trim() || `Clip ${captured.clipNumber} · f${captured.frame}`;

  const outcome = commitWithUndoToast(editor, () => {
    const [addedSlot] = addPictures(editor.state, [{ file: captured.file }]);
    const added = (editor.state.pictures ?? []).find((item) => item.slot === addedSlot);
    if (added && autoTitle) added.title = autoTitle;
    return addedSlot;
  }, {
    afterCommit: () => {
      editor.renderRefmods?.();
      editor.pictures?.render?.();
    },
    toast: (addedSlot) => `Grabbed Clip ${captured.clipNumber} f${captured.frame} to @${addedSlot}`,
  });
  if (!outcome.committed) {
    throw new Error(outcome.readOnly
      ? 'Timeline is currently read-only.'
      : (editor.followNote || 'Could not commit timeline changes.'));
  }
  const slot = outcome.result;

  return {
    ok: true,
    action: 'grab_picture',
    slot,
    title: autoTitle,
    file: captured.file,
    sha256: captured.sha256,
    boxId: captured.boxId,
    clipNumber: captured.clipNumber,
    frame: captured.frame,
  };
}

/**
 * Prioritize Cast entities on set in `boxIndex` first, followed by remaining Cast entities.
 */
export function listCastCaptureEntities(state, boxIndex) {
  const entities = Array.isArray(state?.bible?.entities) ? state.bible.entities : [];
  if (!entities.length) return [];
  const box = state?.boxes?.[boxIndex] ?? null;
  const onSetIds = new Set([
    ...(Array.isArray(box?.schedule?.entities) ? box.schedule.entities : []),
    ...(box?.schedule?.place ? [box.schedule.place] : []),
    ...Object.values(box?.cast ?? {}),
  ].filter(Boolean));
  return [...entities]
    .map((entity, idx) => ({
      entity,
      id: entity.id,
      name: entity.name || entity.id,
      kind: entity.kind || 'character',
      onSet: onSetIds.has(entity.id),
      order: idx,
    }))
    .sort((a, b) => (Number(b.onSet) - Number(a.onSet)) || (a.order - b.order));
}

function defaultLookDescription(entity, boxes, targetBoxIndex, slot) {
  const existingLook = (entity.looks ?? []).find((l) => l.from === boxes[targetBoxIndex]?.id);
  if (existingLook && typeof existingLook.description === 'string' && existingLook.description.trim()) {
    return existingLook.description;
  }
  const lookNum = model.lookAt(entity, boxes, targetBoxIndex);
  const activeDesc = lookNum ? (entity.looks?.[lookNum - 1]?.description ?? '') : (entity.description ?? '');
  const cleaned = String(activeDesc || '').trim();
  if (cleaned) return cleaned;
  return `${entity.name || entity.id} in @${slot}`;
}

/**
 * 3) Pin Frame as Cast Entity Portrait or Updated Mid-Film Look.
 * - `mode: 'look'`: attaches captured `@imageN` as an updated `entity.looks` entry starting at `fromScope` (`'next'` or `'current'`)
 *   so downstream scenes preserve mid-video costume, prop, hair, or lighting evolution without overwriting earlier scenes!
 * - `mode: 'portrait'`: attaches captured `@imageN` directly to `entity.pictures`.
 */
export async function pinFrameToCastEntity(editor, match, {
  entityId,
  mode = 'look',
  fromScope = 'next',
  description = '',
  fetchImpl = globalThis.fetch,
} = {}) {
  if (!editor || isEditorReadOnly(editor)) throw new Error('Timeline is currently read-only.');
  const entities = editor.state?.bible?.entities;
  if (!Array.isArray(entities) || !entities.length) {
    throw new Error('Add a Cast character, place, or prop first before pinning a Cast frame.');
  }
  const entity = entities.find((item) => item.id === entityId);
  if (!entity) throw new Error('Choose a valid Cast entity.');

  const captured = await extractAndPinPlayheadFrame(editor, match, { pin: true, fetchImpl });
  const boxes = editor.state.boxes;
  const ti = tracks.enabled(editor.state) ? tracks.buildIndex(editor.state) : null;
  const nextAdj = tracks.followingIndex(editor.state, captured.boxIndex, ti);
  const nextIndex = nextAdj !== null ? nextAdj : (captured.boxIndex + 1 < boxes.length ? captured.boxIndex + 1 : null);

  const effectiveMode = mode === 'portrait' ? 'portrait' : 'look';
  const lookBoxIndex = (fromScope === 'next' && nextIndex !== null) ? nextIndex : captured.boxIndex;
  const lookFromBox = boxes[lookBoxIndex] ?? boxes[captured.boxIndex];
  const picTitle = effectiveMode === 'portrait'
    ? `${entity.name} · Portrait (Clip ${captured.clipNumber} f${captured.frame})`
    : `${entity.name} · Look from Clip ${lookBoxIndex + 1} (f${captured.frame})`;

  const [slot] = addPictures(editor.state, [{ file: captured.file }]);
  const addedPic = (editor.state.pictures ?? []).find((item) => item.slot === slot);
  if (addedPic) addedPic.title = picTitle;

  let updated = structuredClone(entity);
  if (effectiveMode === 'portrait') {
    const basePics = Array.isArray(updated.pictures) ? updated.pictures : [];
    updated = { ...updated, pictures: [...new Set([...basePics, slot])] };
    if (!String(updated.description || '').trim() && String(description || '').trim()) {
      updated.description = String(description).trim();
    }
  } else {
    const desc = String(description || '').trim() || defaultLookDescription(updated, boxes, lookBoxIndex, slot);
    const existingAtFrom = (updated.looks ?? []).find((l) => l.from === lookFromBox.id);
    const priorPics = existingAtFrom?.pictures?.length
      ? existingAtFrom.pictures
      : picturesAt(updated, boxes, Math.max(0, lookBoxIndex - 1));
    updated = withLook(updated, lookFromBox.id, desc, boxes, priorPics);
    updated = withLookPicture(updated, lookFromBox.id, slot, boxes);
  }
  if (updated.kind === 'character' || updated.kind === 'place') {
    updated = withPin(updated, captured.boxId, captured.frame);
  }

  const noteText = effectiveMode === 'portrait'
    ? `Pinned Clip ${captured.clipNumber} f${captured.frame} (@${slot}) as ${entity.name} portrait.`
    : `Pinned Clip ${captured.clipNumber} f${captured.frame} (@${slot}) as ${entity.name}'s look from Clip ${lookBoxIndex + 1}.`;

  if (typeof editor.cast?.applyEntity === 'function' && typeof editor.host?.bible === 'function') {
    let landed = false;
    try {
      landed = Boolean(await editor.cast.applyEntity(updated, { note: noteText }));
    } finally {
      if (!landed) {
        removePicture(editor.state, slot);
      }
    }
    if (!landed) {
      throw new Error(editor.cast?.note || `Could not update Cast entity ${entity.name}.`);
    }
    editor.pictures?.render?.();
  } else {
    const outcome = commitWithUndoToast(editor, () => {
      editor.state.bible = {
        ...structuredClone(editor.state.bible),
        entities: editor.state.bible.entities.map((item) => (item.id === updated.id ? updated : structuredClone(item))),
      };
      return updated;
    }, {
      afterCommit: () => {
        editor.renderRefmods?.();
        editor.pictures?.render?.();
        editor.cast?.render?.();
      },
      toast: () => noteText,
    });
    if (!outcome.committed) {
      removePicture(editor.state, slot);
      throw new Error(outcome.readOnly
        ? 'Timeline is currently read-only.'
        : (editor.followNote || 'Could not commit timeline changes.'));
    }
  }

  return {
    ok: true,
    action: 'pin_cast',
    mode: effectiveMode,
    entityId: updated.id,
    entityName: updated.name,
    slot,
    fromBoxId: effectiveMode === 'look' ? lookFromBox.id : null,
    fromClipNumber: effectiveMode === 'look' ? lookBoxIndex + 1 : null,
    file: captured.file,
    sha256: captured.sha256,
    frame: captured.frame,
    note: noteText,
  };
}

// Enumerate valid playhead-capture guide destinations for `boxIndex` (Next Clip First, Current Clip First, Current Clip Last).
export function resolveGuideCaptureTargets(state, boxIndex, { context = 39, trackIndex = null } = {}) {
  const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
  if (boxIndex < 0 || boxIndex >= boxes.length) return [];
  const ti = trackIndex?.trackIndex ?? trackIndex ?? (tracks.enabled(state) ? tracks.buildIndex(state) : null);
  const currentBox = boxes[boxIndex];
  const nextAdj = tracks.followingIndex(state, boxIndex, ti);
  const nextIndex = nextAdj !== null ? nextAdj : (boxIndex + 1 < boxes.length ? boxIndex + 1 : null);
  const nextBox = nextIndex !== null ? boxes[nextIndex] : null;
  const items = [];
  if (nextBox) {
    items.push({
      id: 'next_first',
      boxId: nextBox.id,
      boxIndex: nextIndex,
      clipNumber: nextIndex + 1,
      target: { kind: 'first' },
      disabled: false,
      reason: '',
      label: `Clip ${nextIndex + 1} · First frame (next clip)`,
    });
  }
  items.push({
    id: 'current_first',
    boxId: currentBox.id,
    boxIndex,
    clipNumber: boxIndex + 1,
    target: { kind: 'first' },
    disabled: false,
    reason: '',
    label: `Clip ${boxIndex + 1} · First frame (current clip)`,
  });
  const contNext = model.continuingFollower(state, boxIndex, ti);
  const loopClosing = contNext === null && model.isLoopClosing(state, boxIndex, ti);
  const hasDistinctLast = frameTargets(state, boxIndex, context, ti).some((item) => item.target?.kind === 'last');
  if (contNext !== null) {
    items.push({
      id: 'current_last',
      boxId: boxes[contNext].id,
      boxIndex: contNext,
      clipNumber: contNext + 1,
      target: { kind: 'first' },
      delegatedFromBoxId: currentBox.id,
      disabled: false,
      reason: `Clip ${boxIndex + 1} continues into Clip ${contNext + 1}; sets Clip ${contNext + 1} · First frame.`,
      label: `Clip ${boxIndex + 1} · Last → Clip ${contNext + 1} First`,
    });
  } else if (loopClosing) {
    const firstIdx = model.firstClipIndex(state, ti) ?? 0;
    items.push({
      id: 'current_last',
      boxId: boxes[firstIdx].id,
      boxIndex: firstIdx,
      clipNumber: firstIdx + 1,
      target: { kind: 'first' },
      delegatedFromBoxId: currentBox.id,
      disabled: false,
      reason: `Loop to start links Clip ${boxIndex + 1}'s Last frame to Clip ${firstIdx + 1} · First frame.`,
      label: `Clip ${boxIndex + 1} · Last → Clip ${firstIdx + 1} First (loop)`,
    });
  } else {
    items.push({
      id: 'current_last',
      boxId: currentBox.id,
      boxIndex,
      clipNumber: boxIndex + 1,
      target: hasDistinctLast ? { kind: 'last' } : { kind: 'first' },
      disabled: false,
      reason: '',
      label: `Clip ${boxIndex + 1} · Last frame (current clip)`,
    });
  }
  return items;
}

function fallbackBoundaryForBox(editor, targetBoxId) {
  const boxes = editor.state?.boxes ?? [];
  const idx = boxes.findIndex((b) => b.id === targetBoxId);
  const prevId = idx > 0 ? boxes[idx - 1]?.id : undefined;
  const rendered = (i) => {
    if (i == null || i < 0 || i >= boxes.length) return false;
    if (typeof editor.isClipRendered === 'function') return Boolean(editor.isClipRendered(i));
    return isStatusBoxRendered(extractStatusBox(editor.status, boxes[i], i));
  };
  return {
    a: prevId,
    b: boxes[idx]?.id,
    renderedA: Boolean(prevId && rendered(idx - 1)),
    renderedB: Boolean(boxes[idx] && rendered(idx)),
  };
}

/**
 * 4) Set as Next Clip's First Frame (or Current Clip First/Last Guide).
 * Undo-safe wiring into `box.previews` guide slot + `state.continuity.anchors`.
 */
export async function setFrameAsClipGuide(editor, match, {
  destination = 'next_first',
  fetchImpl = globalThis.fetch,
} = {}) {
  if (!editor || isEditorReadOnly(editor)) throw new Error('Timeline is currently read-only.');
  const delegatesToFrameImages = typeof editor.frameImages?.accept === 'function'
    && typeof editor.host?.readBoundary === 'function'
    && typeof editor.host?.pinGuide === 'function';
  const captured = await extractAndPinPlayheadFrame(editor, match, { pin: !delegatesToFrameImages, fetchImpl });
  const context = editor.host?.context?.() ?? 39;
  const options = resolveGuideCaptureTargets(editor.state, captured.boxIndex, { context });
  const chosen = options.find((opt) => opt.id === destination) ?? options[0] ?? null;
  if (!chosen || chosen.disabled) {
    throw new Error(chosen?.reason || `Guide destination '${destination}' is unavailable for Clip ${captured.clipNumber}.`);
  }

  if (typeof editor.frameImages?.accept === 'function' && typeof editor.host?.readBoundary === 'function') {
    await editor.frameImages.accept(captured.file, {
      boxId: chosen.boxId,
      target: structuredClone(chosen.target),
    });
  } else {
    const boundary = typeof editor.host?.readBoundary === 'function'
      ? await editor.host.readBoundary(chosen.boxId)
      : fallbackBoundaryForBox(editor, chosen.boxId);
    const nextState = structuredClone(editor.state);
    applyFrameGuide(nextState, chosen.boxId, chosen.target, captured.file, { context, boundary });
    if (typeof captured.sha256 === 'string' && /^[a-f0-9]{64}$/.test(captured.sha256)) {
      acceptSceneAnchor(nextState, chosen.boxId, chosen.target, { file: captured.file, sha256: captured.sha256 });
    }
    const outcome = commitWithUndoToast(editor, () => {
      editor.state = nextState;
      return chosen;
    }, {
      toast: () => `Pinned Clip ${captured.clipNumber} f${captured.frame} as ${chosen.label}`,
    });
    if (!outcome.committed) {
      throw new Error(outcome.readOnly
        ? 'Timeline is currently read-only.'
        : (editor.followNote || 'Could not commit timeline changes.'));
    }
  }
  editor.openStillTarget?.(chosen.boxId, structuredClone(chosen.target));

  return {
    ok: true,
    action: 'set_guide',
    destination: chosen.id,
    targetBoxId: chosen.boxId,
    targetClipNumber: chosen.clipNumber,
    target: chosen.target,
    label: chosen.label,
    file: captured.file,
    sha256: captured.sha256,
    frame: captured.frame,
  };
}

/**
 * 5) Open `keyframe_chunk` "Fix Still Frame" Patch Here.
 * Prepares a surgical keyframe patch anchored right at the paused local frame (never auto-queues GPU!).
 */
export function openKeyframeFixPatchAtFrame(editor, match, {
  windowFrames = 17,
  eventTarget = null,
} = {}) {
  if (!editor || isEditorReadOnly(editor)) {
    throw new Error('Timeline is currently read-only.');
  }
  const target = resolveCaptureClipTarget(editor.state, match);
  if (!target) throw new Error('Move the playhead onto a rendered clip frame first.');
  assertClipRenderedForCapture(editor, target.boxIndex, target.clipNumber);

  const dispatchNode = eventTarget ?? editor.trackEl ?? editor.laneEl ?? editor.root;
  const viewer = detectActiveViewerContext(editor, dispatchNode);
  viewer.pause?.();

  const box = target.box;
  const boxIndex = target.boxIndex;
  const k = target.frame;

  // Reuse an existing non-bypassed keyframe_chunk already anchored at or covering `k` if its range matches,
  // or if an active [In, Out] range on this clip already encloses `k`, use that exact range!
  const activeRange = editor.activeRange?.() ?? null;
  const activeCls = activeRange ? editor.classifyActiveRange?.(activeRange) : null;
  const trimIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
  const visible = Math.max(1, model.visibleFrames(editor.state, boxIndex));
  const rendered = Math.max(visible + trimIn, model.renderedFrames(editor.state, boxIndex));
  const trimOut = Math.min(rendered, trimIn + visible);

  let localIn;
  let localOut;
  if (activeCls?.kind === 'clip' && activeCls.boxIndex === boxIndex && k >= activeCls.localIn && k < activeCls.localOut) {
    localIn = activeCls.localIn;
    localOut = activeCls.localOut;
  } else {
    const existingCovering = (box.patches ?? []).find(
      (p) => !p.bypass && p.kind === 'keyframe_chunk' && p.guide_frame === k && k >= p.in_frame && k < p.out_frame,
    );
    if (existingCovering) {
      selectClipOnEditor(editor, boxIndex);
      editor.inspect?.({ kind: 'patch', boxId: box.id, patchId: existingCovering.id });
      dispatchNode?.dispatchEvent?.(new CustomEvent('h3c-inspect', {
        bubbles: true,
        detail: { kind: 'patch', boxId: box.id, patchId: existingCovering.id, reveal: true },
      }));
      return {
        ok: true,
        action: 'open_keyframe_patch',
        boxId: box.id,
        boxIndex,
        patchId: existingCovering.id,
        guideFrame: k,
        inFrame: existingCovering.in_frame,
        outFrame: existingCovering.out_frame,
        existing: true,
      };
    }
    const span = Math.max(1, Math.round(Number(windowFrames) || 17));
    const minBound = k >= trimIn && k < trimOut ? trimIn : 0;
    const maxBound = k >= trimIn && k < trimOut ? trimOut : rendered;
    const half = Math.floor(span / 2);
    localIn = Math.max(minBound, k - half);
    localOut = Math.min(maxBound, localIn + span);
    localIn = Math.max(minBound, localOut - span);
    if (localOut <= localIn) {
      localIn = Math.max(0, Math.min(k, rendered - 1));
      localOut = Math.min(rendered, localIn + 1);
    }
  }

  const clipStart = tracks.startFrame(editor.state, box.id, (_item, i) => model.visibleFrames(editor.state, i));
  const withinVisible = localIn >= trimIn && localOut <= trimOut;
  if (withinVisible && typeof editor.createKeyframePatchFromRange === 'function') {
    const globalIn = clipStart + (localIn - trimIn);
    const globalOut = clipStart + (localOut - trimIn);
    const globalPlayhead = clipStart + (k - trimIn);
    editor.setRange?.(globalIn, globalOut);
    editor.setPlayhead?.(globalPlayhead);
    const res = editor.createKeyframePatchFromRange({
      inFrame: globalIn,
      outFrame: globalOut,
      playheadFrame: globalPlayhead,
    });
    if (res?.routed === 'patch') {
      dispatchNode?.dispatchEvent?.(new CustomEvent('h3c-inspect', {
        bubbles: true,
        detail: { kind: 'patch', boxId: box.id, patchId: res.patchId, reveal: true },
      }));
      return {
        ok: true,
        action: 'open_keyframe_patch',
        boxId: box.id,
        boxIndex,
        patchId: res.patchId,
        guideFrame: k,
        inFrame: localIn,
        outFrame: localOut,
        existing: Boolean(res.existing),
      };
    }
    if (res?.error) throw new Error(res.error);
  }

  // Fallback for raw-take frames outside [trim_in, trim_out) or standalone editor test harnesses.
  const context = model.isFresh(editor.state, boxIndex) ? 0 : (editor.host?.context?.() ?? 39);
  const carryBudget = Math.max(model.GRID_BASE, editor.host?.context?.() ?? 39);
  let snapped = null;
  try {
    snapped = model.computeSnappedPatchWindow(rendered, context, localIn, localOut, 'keep_ending', carryBudget, model.maxFrames(editor.state));
  } catch { /* optional snapped readout */ }

  const outcome = commitWithUndoToast(editor, () => {
    const id = model.addPatch(editor.state, boxIndex, {
      kind: 'keyframe_chunk',
      in_frame: localIn,
      out_frame: localOut,
      guide_frame: k,
      snapped_start: snapped?.snapped_start ?? null,
      snapped_end: snapped?.snapped_end ?? null,
      exit_mode: 'keep_ending',
      audio_mode: 'keep_original',
    }, { bypassOverlapping: true });
    selectClipOnEditor(editor, boxIndex);
    return id;
  }, {
    toast: () => `Prepared Keyframe Fix patch on Clip ${boxIndex + 1} (f${localIn}–f${localOut})`,
  });
  if (!outcome.committed) {
    throw new Error(outcome.readOnly
      ? 'Timeline is currently read-only.'
      : (editor.followNote || 'Could not commit timeline changes.'));
  }
  const patchId = outcome.result;
  editor.inspect?.({ kind: 'patch', boxId: box.id, patchId });
  dispatchNode?.dispatchEvent?.(new CustomEvent('h3c-inspect', {
    bubbles: true,
    detail: { kind: 'patch', boxId: box.id, patchId, reveal: true },
  }));

  return {
    ok: true,
    action: 'open_keyframe_patch',
    boxId: box.id,
    boxIndex,
    patchId,
    guideFrame: k,
    inFrame: localIn,
    outFrame: localOut,
    existing: false,
  };
}

// ============================================================================
// Interactive Frame Capture Popover Controller
// ============================================================================

let activePopoverController = null;

export class FrameCaptureController {
  constructor({
    transport = null,
    sequencePlayer = null,
    getEditor = null,
    fps = FPS,
    fetchImpl = undefined,
  } = {}) {
    injectFrameCaptureStyle();
    this.transport = transport;
    this.sequencePlayer = sequencePlayer;
    this._getEditor = typeof getEditor === 'function' ? getEditor : null;
    this.fps = fps;
    this.fetchImpl = fetchImpl;
    this.popover = null;
    this.trigger = null;
    this.busy = false;
    this.statusText = '';
    this.statusKind = 'idle'; // 'idle' | 'busy' | 'ok' | 'error'
    this._selectedCastId = '';
    this._selectedCastMode = 'look_next';
    this._selectedGuideDest = 'next_first';
    this._cleanupListeners = null;
    this._focusManager = null;
    this.onGrabFrame = null;
    this.onSlotSaved = null;
    this.canGrabFrame = null;
    this.getShortcutMode = null;
  }

  configure({ onGrabFrame, onSlotSaved, canGrabFrame, getShortcutMode } = {}) {
    if (onGrabFrame !== undefined) this.onGrabFrame = onGrabFrame;
    if (onSlotSaved !== undefined) this.onSlotSaved = onSlotSaved;
    if (canGrabFrame !== undefined) this.canGrabFrame = canGrabFrame;
    if (getShortcutMode !== undefined) this.getShortcutMode = getShortcutMode;
  }

  _shortcutMode(studioRoot = null) {
    if (typeof this.getShortcutMode === 'function') {
      return normalizeShortcutMode(this.getShortcutMode());
    }
    const root = studioRoot ?? findAncestorByClass(this.contextNode(), 'h3cx-studio');
    if (root?.dataset?.shortcutMode) {
      return normalizeShortcutMode(root.dataset.shortcutMode);
    }
    if (this.transport?.shortcutMode) {
      return normalizeShortcutMode(this.transport.shortcutMode);
    }
    return loadShortcutPrefs().mode;
  }

  _shortcutPrefs(studioRoot = null) {
    const root = studioRoot ?? findAncestorByClass(this.contextNode(), 'h3cx-studio');
    if (root?._shortcutPrefs) {
      return resolvePrefsInput(root._shortcutPrefs);
    }
    if (this.transport?.shortcutPrefs) {
      return resolvePrefsInput(this.transport.shortcutPrefs);
    }
    const saved = loadShortcutPrefs();
    const mode = this._shortcutMode(root);
    return resolvePrefsInput({ ...saved, mode });
  }

  get isOpen() {
    return Boolean(this.popover && !this.popover.hidden && this.popover.parentNode && !hasHiddenAncestor(this.popover));
  }

  contextNode() {
    return this.trigger ?? this.transport?.root ?? this.sequencePlayer?.root ?? null;
  }

  resolveEditor() {
    if (this._getEditor) {
      const ed = this._getEditor();
      if (ed) return ed;
    }
    return resolveEditorFromNode(this.contextNode());
  }

  sync() {
    this.ensureStudioShortcuts();
    if (this.popover && !this.isOpen) {
      this.close({ restoreFocus: false });
      return;
    }
    if (this.isOpen) this.renderPopover();
  }

  ensureStudioShortcuts() {
    const anchor = this.transport?.root ?? this.sequencePlayer?.root ?? null;
    const studioRoot = findAncestorByClass(anchor, 'h3cx-studio');
    if (!studioRoot || studioShortcutBound.has(studioRoot)) return;
    studioShortcutBound.add(studioRoot);

    studioRoot.addEventListener('keydown', (event) => {
      if (event.defaultPrevented || event.isComposing || event.repeat) return;
      const prefs = this._shortcutPrefs(studioRoot);
      const isMatch = matchesActionShortcut(event, 'matchFrame', prefs, 'studio');
      const isCapture = !isMatch && matchesActionShortcut(event, 'frameCapture', prefs, 'studio');
      if (!isMatch && !isCapture) return;
      const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
      if (isEditableTarget(event.target) || isEditableTarget(activeEl)) return;
      const openDialog = findDescendant(studioRoot, (n) => n.tagName === 'DIALOG' && Boolean(n.open));
      if (openDialog) return;
      const focusView = findDescendant(studioRoot, (n) => n.classList?.contains?.('h3cx-focus') && !n.hidden);
      if (focusView) return;

      const editor = resolveEditorFromNode(studioRoot);
      if (!editor?.state?.boxes?.length) return;

      if (isMatch) {
        event.preventDefault?.();
        event.stopPropagation?.();
        const { match } = resolveLivePlayheadMatch(editor, studioRoot, { fps: this.fps });
        if (match && match.kind !== 'gap') {
          executeMatchFrame(editor, match, { eventTarget: this.transport?.root ?? studioRoot, fps: this.fps });
        }
        return;
      }

      const btn = findDescendant(studioRoot, (n) => n.dataset?.actionId === 'frame-capture') ?? anchor;
      if (btn && btn.disabled) return;
      event.preventDefault?.();
      event.stopPropagation?.();
      this.toggle(btn);
    });
  }

  toggle(trigger = null) {
    if (this.isOpen && (!trigger || this.trigger === trigger)) {
      this.close({ restoreFocus: true });
      return false;
    }
    this.open(trigger);
    return true;
  }

  open(trigger = null) {
    injectFrameCaptureStyle();
    if (activePopoverController && activePopoverController !== this) {
      activePopoverController.close({ restoreFocus: false });
    }
    this.close({ restoreFocus: false });
    activePopoverController = this;

    this.trigger = trigger ?? this.transport?.root ?? this.sequencePlayer?.root ?? null;
    this.trigger?.setAttribute?.('aria-expanded', 'true');
    this.statusText = '';
    this.statusKind = 'idle';

    // Pause active playback on open so the editor inspects & captures the exact paused frame.
    const editor = this.resolveEditor();
    if (editor) {
      const viewer = detectActiveViewerContext(editor, this.contextNode());
      viewer.pause?.();
    }

    const pop = this.popover = el('div', 'h3cfc-popover');
    pop.setAttribute('data-h3c-surface', '');
    pop.setAttribute('role', 'dialog');
    pop.setAttribute('aria-modal', 'true');
    pop.setAttribute('aria-label', 'Match Frame and Playhead Capture');
    pop.tabIndex = -1;

    const studioRoot = findAncestorByClass(this.contextNode(), 'h3cx-studio');
    const mountHost = studioRoot ?? (typeof document !== 'undefined' ? (document.body ?? document.head) : null);
    mountHost?.append?.(pop);

    this.renderPopover();
    this._positionPopover();
    this._installGlobalIsolation(studioRoot);

    const firstBtn = findDescendant(pop, (n) => n.tagName === 'BUTTON' && !n.disabled && !n.classList?.contains?.('h3cfc-close'));
    this._focusManager = createModalFocusManager({
      container: () => this.popover,
      initialFocus: () => firstBtn ?? this.popover,
      fallbackFocus: () => this.trigger,
      restoreFocus: false,
    });
    this._focusManager.activate({ previousFocus: this.trigger, initialFocus: firstBtn ?? pop, focus: false });
    (firstBtn ?? pop).focus?.({ preventScroll: true });
    return pop;
  }

  close({ restoreFocus = false } = {}) {
    this._cleanupListeners?.();
    this._cleanupListeners = null;
    this._focusManager?.deactivate({ restoreFocus: false });
    this._focusManager = null;
    const prevTrigger = this.trigger;
    const pop = this.popover;
    this.popover = null;
    this.trigger = null;
    if (activePopoverController === this) activePopoverController = null;
    prevTrigger?.setAttribute?.('aria-expanded', 'false');
    pop?.remove?.();
    if (restoreFocus && prevTrigger && prevTrigger.isConnected !== false) {
      prevTrigger.focus?.({ preventScroll: true });
    }
  }

  destroy() {
    this.close({ restoreFocus: false });
  }

  _positionPopover() {
    const pop = this.popover;
    const trigger = this.trigger;
    if (!pop || !trigger || typeof trigger.getBoundingClientRect !== 'function') return;
    const rect = trigger.getBoundingClientRect();
    if (!rect || (!rect.width && !rect.height)) return;
    const vw = typeof globalThis.innerWidth === 'number' && globalThis.innerWidth > 0 ? globalThis.innerWidth : 1280;
    const vh = typeof globalThis.innerHeight === 'number' && globalThis.innerHeight > 0 ? globalThis.innerHeight : 800;
    const popRect = typeof pop.getBoundingClientRect === 'function' ? pop.getBoundingClientRect() : null;
    const width = Math.min(352, (popRect?.width > 0 && popRect.width < vw ? popRect.width : 336));
    const height = Math.min(520, (popRect?.height > 0 && popRect.height < vh ? popRect.height : 380));
    const left = clamp(rect.right - width, 8, Math.max(8, vw - width - 8));
    const spaceAbove = rect.top - 10;
    const spaceBelow = vh - rect.bottom - 10;
    const top = spaceBelow < height && spaceAbove > spaceBelow
      ? Math.max(8, rect.top - height - 6)
      : clamp(rect.bottom + 6, 8, Math.max(8, vh - height - 8));
    pop.style.left = `${Math.round(left)}px`;
    pop.style.top = `${Math.round(top)}px`;
  }

  _installGlobalIsolation(studioRoot) {
    const onCaptureKeydown = (event) => {
      if (!this.isOpen) {
        if (this.popover) this.close({ restoreFocus: false });
        return;
      }
      if (event.key === 'Escape') {
        event.preventDefault?.();
        event.stopPropagation?.();
        event.stopImmediatePropagation?.();
        this.close({ restoreFocus: true });
      }
    };
    const onCapturePointerDown = (event) => {
      if (!this.isOpen) {
        if (this.popover) this.close({ restoreFocus: false });
        return;
      }
      const target = event.target;
      if (!target) return;
      if (this.popover?.contains?.(target) || this.trigger?.contains?.(target)) return;
      this.close({ restoreFocus: false });
    };

    const targets = [];
    if (typeof globalThis.window !== 'undefined' && typeof globalThis.window.addEventListener === 'function') {
      targets.push(globalThis.window);
    }
    if (typeof document !== 'undefined' && typeof document.addEventListener === 'function' && !targets.includes(document)) {
      targets.push(document);
    }
    if (studioRoot && typeof studioRoot.addEventListener === 'function' && !targets.includes(studioRoot)) {
      targets.push(studioRoot);
    }
    if (this.popover && typeof this.popover.addEventListener === 'function') {
      this.popover.addEventListener('keydown', (event) => {
        if (!this.isOpen) return;
        if (event.key === 'Escape') {
          event.preventDefault?.();
          event.stopPropagation?.();
          event.stopImmediatePropagation?.();
          this.close({ restoreFocus: true });
          return;
        }
        // Keep NLE single-key shortcuts (Space, S, M, Delete, J/K/L, I/O) from leaking out of the open popover to Studio.key().
        event.stopPropagation?.();
      });
    }
    const onBodyFocusGuard = (event) => {
      if (!this.isOpen) {
        if (this.popover) this.close({ restoreFocus: false });
        return;
      }
      if (event.key === 'Escape') {
        event.preventDefault?.();
        event.stopPropagation?.();
        event.stopImmediatePropagation?.();
        this.close({ restoreFocus: true });
        return;
      }
      const docBody = typeof document !== 'undefined' ? document.body : null;
      const docEl = typeof document !== 'undefined' ? document.documentElement : null;
      if (event.target && (event.target === docBody || event.target === docEl)) {
        this.popover?.focus?.({ preventScroll: true });
        if (event.key !== 'Tab') {
          if (event.key === ' ' || event.code === 'Space' || event.key === 'Delete' || event.key === 'Backspace') {
            event.preventDefault?.();
          }
          event.stopPropagation?.();
          event.stopImmediatePropagation?.();
        }
      }
    };
    for (const t of targets) {
      t.addEventListener('keydown', onBodyFocusGuard, true);
      t.addEventListener('pointerdown', onCapturePointerDown, true);
    }
    this._cleanupListeners = () => {
      for (const t of targets) {
        t.removeEventListener?.('keydown', onBodyFocusGuard, true);
        t.removeEventListener?.('pointerdown', onCapturePointerDown, true);
      }
    };
  }

  _setStatus(kind, text) {
    this.statusKind = kind;
    this.statusText = text;
    if (this.isOpen) this.renderPopover();
  }

  async _runAction(label, task, { closeOnSuccess = false } = {}) {
    if (this.busy) return null;
    this.busy = true;
    this._setStatus('busy', label);
    try {
      const res = await task();
      this.busy = false;
      if (closeOnSuccess) {
        this.close({ restoreFocus: false });
        return res;
      }
      if (this.isOpen) this.renderPopover();
      return res;
    } catch (error) {
      this.busy = false;
      this._setStatus('error', error?.message ?? String(error));
      return null;
    }
  }

  renderPopover() {
    const pop = this.popover;
    if (!pop) return;
    const prevActive = typeof document !== 'undefined' ? document.activeElement : null;
    const hadFocusInside = Boolean(
      prevActive && (prevActive === pop || pop.contains?.(prevActive)),
    );
    const prevActionId = hadFocusInside ? (prevActive?.dataset?.captureAction ?? null) : null;
    const prevSelectId = hadFocusInside ? (prevActive?.dataset?.captureSelect ?? null) : null;
    const prevWasClose = Boolean(hadFocusInside && prevActive?.classList?.contains?.('h3cfc-close'));

    const editor = this.resolveEditor();
    const readOnly = Boolean(editor?.readOnly?.length);
    const { match } = editor ? resolveLivePlayheadMatch(editor, this.contextNode(), { fps: this.fps }) : { match: null };
    const captureTarget = editor && match ? resolveCaptureClipTarget(editor.state, match) : null;
    const clipRendered = Boolean(
      captureTarget
      && (editor.status == null || typeof editor.isClipRendered !== 'function' || editor.isClipRendered(captureTarget.boxIndex)),
    );
    const canMutateCapture = Boolean(editor && !readOnly && captureTarget && clipRendered && !this.busy);

    // Header
    const head = el('div', 'h3cfc-head');
    const titleWrap = el('span', 'h3cfc-title');
    titleWrap.append(icon('camera'), el('span', null, 'Match & Capture Frame'));
    const closeBtn = el('button', 'h3cfc-close');
    closeBtn.type = 'button';
    decorateIcon(closeBtn, 'close', 'Close');
    closeBtn.addEventListener('click', (ev) => {
      ev.preventDefault?.();
      ev.stopPropagation?.();
      this.close({ restoreFocus: true });
    });
    head.append(titleWrap, closeBtn);

    // Target readout card
    const targetCard = el('div', 'h3cfc-target');
    if (!editor || !match) {
      targetCard.append(
        el('div', 'h3cfc-target-main', 'No active clip at playhead'),
        el('div', 'h3cfc-target-sub', 'Add or select a clip on the timeline first.'),
      );
    } else if (match.kind === 'gap') {
      targetCard.append(
        el('div', 'h3cfc-target-main', `Empty track gap · ${formatShortTimecode(match.timelineFrame, this.fps)}`),
        el('div', 'h3cfc-target-sub', 'Scrub onto a clip or bridge to match or capture.'),
      );
    } else if (match.kind === 'bridge') {
      const modeLabel = match.bridgeMode === 'edit' ? '0s edit bridge' : `${match.bridgeMode} bridge`;
      targetCard.append(
        el('div', 'h3cfc-target-main', `Bridge → Clip ${match.clipNumber} · local f${match.sourceFrame}`),
        el('div', 'h3cfc-target-sub',
          `${modeLabel} (${match.bridgeFrames}f) · timeline ${formatShortTimecode(match.timelineFrame, this.fps)}`),
      );
    } else if (match.kind === 'patch') {
      const kindMap = {
        ai_chunk: 'Visual AI patch',
        keyframe_chunk: 'Keyframe Fix patch',
        audio_patch: 'Audio patch',
        take: 'Comp take',
      };
      targetCard.append(
        el('div', 'h3cfc-target-main',
          `Clip ${match.clipNumber} · ${kindMap[match.patchKind] ?? 'Patch'} · source f${match.sourceFrame}`),
        el('div', 'h3cfc-target-sub',
          `Patch ${match.patchId} (+${match.patchFrame}f) · timeline ${formatShortTimecode(match.timelineFrame, this.fps)}`),
      );
    } else {
      const renderNote = clipRendered ? '' : ' · unrendered';
      targetCard.append(
        el('div', 'h3cfc-target-main', `Clip ${match.clipNumber} · source f${match.sourceFrame}${renderNote}`),
        el('div', 'h3cfc-target-sub',
          `Visible f${match.visibleFrame} · timeline ${formatShortTimecode(match.timelineFrame, this.fps)}`),
      );
    }

    const makeActionBtn = ({ actionId, iconName, text, kbd = '', primary = false, disabled = false, title = '', onClick }) => {
      const btn = el('button', `h3cfc-btn${primary ? ' h3cfc-btn-primary' : ''}`);
      btn.type = 'button';
      btn.dataset.captureAction = actionId;
      btn.disabled = disabled;
      if (title) btn.title = title;
      const left = el('span', 'h3cfc-btn-left');
      left.append(icon(iconName), el('span', null, text));
      btn.append(left);
      if (kbd) btn.append(el('span', 'h3cfc-kbd', kbd));
      btn.addEventListener('click', (ev) => {
        ev.preventDefault?.();
        ev.stopPropagation?.();
        onClick(ev);
      });
      return btn;
    };

    // Group 1: NLE Match Frame
    const shortcutPrefs = this._shortcutPrefs();
    const matchKbd = formatShortcutHint('matchFrame', shortcutPrefs);
    const grabKbd = formatShortcutHint('grabFrame', shortcutPrefs);
    const matchGroup = el('div', 'h3cfc-group');
    const matchLabel = match?.kind === 'bridge'
      ? `Match Frame → Bridge before Clip ${match.clipNumber} (f${match.sourceFrame})`
      : match?.kind === 'patch'
        ? `Match Frame → Clip ${match.clipNumber} · Patch ${match.patchId} (f${match.sourceFrame})`
        : match?.kind === 'clip'
          ? `Match Frame → Clip ${match.clipNumber} take (f${match.sourceFrame})`
          : 'Match Frame (Jump to Source)';
    matchGroup.append(makeActionBtn({
      actionId: 'match-frame',
      iconName: 'viewer',
      text: matchLabel,
      kbd: matchKbd,
      primary: true,
      disabled: !editor || !match || match.kind === 'gap' || this.busy,
      title: 'Switch viewer directly to the underlying Clip, Bridge, or Patch at its exact local source frame',
      onClick: () => {
        executeMatchFrame(editor, match, { eventTarget: this.contextNode(), fps: this.fps });
        this.close({ restoreFocus: false });
      },
    }));

    // Group 2: Download PNG, Save to Slots (@image17+) & Surgical Fix Frame Patch
    const quickGroup = el('div', 'h3cfc-group');
    quickGroup.append(el('span', 'h3cfc-label', 'Capture & Retouch'));

    const unrenderedHint = captureTarget && !clipRendered
      ? `Render Clip ${captureTarget.clipNumber} first before extracting frames.`
      : readOnly ? 'Timeline is read-only.' : '';
    const canDownloadPng = typeof this.onGrabFrame === 'function'
      ? Boolean((typeof this.canGrabFrame === 'function' ? this.canGrabFrame() : clipRendered) && !this.busy)
      : false;

    if (typeof this.onGrabFrame === 'function') {
      quickGroup.append(
        makeActionBtn({
          actionId: 'download-png',
          iconName: 'download',
          text: 'Download PNG',
          kbd: grabKbd,
          disabled: !canDownloadPng,
          title: grabKbd
            ? `Download the current frame as a PNG file (${grabKbd})`
            : 'Download the current frame as a PNG file',
          onClick: () => {
            this.close({ restoreFocus: false });
            this.onGrabFrame({ mode: 'download' });
          },
        }),
      );
    }

    quickGroup.append(
      makeActionBtn({
        actionId: 'grab-picture',
        iconName: 'refs',
        text: captureTarget
          ? `Save to Slots (Clip ${captureTarget.clipNumber} · f${captureTarget.frame})`
          : 'Save to Slots (@image17+)',
        disabled: !canMutateCapture,
        title: unrenderedHint || 'Extract exact PNG at playhead and save to Slots (@image17+)',
        onClick: () => this._runAction('Saving frame to Slots…', async () => {
          const res = await grabFrameToPictures(editor, match, { fetchImpl: this.fetchImpl });
          this.onSlotSaved?.(editor, res.slot);
          this._setStatus('ok', `Saved @${res.slot} (${res.title}) to Slots.`);
          return res;
        }),
      }),
      makeActionBtn({
        actionId: 'open-keyframe-patch',
        iconName: 'sparkles',
        text: captureTarget
          ? `Open "Fix Still Frame" Patch Here (f${captureTarget.frame})`
          : 'Open "Fix Still Frame" Patch Here',
        disabled: !canMutateCapture,
        title: unrenderedHint || 'Create or open a surgical keyframe_chunk patch anchored at this exact frame (never auto-renders)',
        onClick: () => this._runAction('Opening Keyframe Fix patch…', async () => {
          const res = openKeyframeFixPatchAtFrame(editor, match, { eventTarget: this.contextNode() });
          return res;
        }, { closeOnSuccess: true }),
      }),
    );

    // Group 3: Pin Frame to Cast Entity (Portrait / Mid-Film Look Evolution)
    const castGroup = el('div', 'h3cfc-group');
    castGroup.append(el('span', 'h3cfc-label', 'Pin to Cast (Mid-Film Look / Portrait)'));
    const castItems = editor && captureTarget ? listCastCaptureEntities(editor.state, captureTarget.boxIndex) : [];
    if (!castItems.length) {
      castGroup.append(makeActionBtn({
        actionId: 'open-cast',
        iconName: 'cast',
        text: 'No Cast entities yet — Open Cast workspace…',
        disabled: !editor || this.busy,
        onClick: () => {
          this.contextNode()?.dispatchEvent?.(new CustomEvent('h3c-show-page', { bubbles: true, detail: { page: 'cast' } }));
          this.close({ restoreFocus: false });
        },
      }));
    } else {
      if (!castItems.some((c) => c.id === this._selectedCastId)) {
        this._selectedCastId = castItems[0].id;
      }
      const hasNextClip = Boolean(
        editor && captureTarget && (
          tracks.followingIndex(editor.state, captureTarget.boxIndex) !== null
          || captureTarget.boxIndex + 1 < editor.state.boxes.length
        ),
      );
      if (!hasNextClip && this._selectedCastMode === 'look_next') {
        this._selectedCastMode = 'look_current';
      }

      const castRow = el('div', 'h3cfc-row');
      const entitySelect = el('select', 'h3cfc-select');
      entitySelect.setAttribute('aria-label', 'Cast entity');
      entitySelect.dataset.captureSelect = 'cast-entity';
      for (const item of castItems) {
        const opt = el('option', null, `${item.onSet ? '★ ' : ''}${item.name} (${item.kind})`);
        opt.value = item.id;
        opt.selected = item.id === this._selectedCastId;
        entitySelect.append(opt);
      }
      entitySelect.value = this._selectedCastId;
      entitySelect.disabled = !canMutateCapture;
      entitySelect.addEventListener('change', () => {
        this._selectedCastId = entitySelect.value;
      });

      const modeSelect = el('select', 'h3cfc-select');
      modeSelect.setAttribute('aria-label', 'Cast pin mode');
      modeSelect.dataset.captureSelect = 'cast-mode';
      const nextClipNum = captureTarget ? captureTarget.clipNumber + 1 : 2;
      const curClipNum = captureTarget ? captureTarget.clipNumber : 1;
      const modes = [
        ...(hasNextClip ? [['look_next', `Updated look (Clip ${nextClipNum}+)`]] : []),
        ['look_current', `Updated look (Clip ${curClipNum}+)`],
        ['portrait', 'Base portrait'],
      ];
      if (!modes.some(([id]) => id === this._selectedCastMode)) {
        this._selectedCastMode = modes[0][0];
      }
      for (const [id, label] of modes) {
        const opt = el('option', null, label);
        opt.value = id;
        opt.selected = id === this._selectedCastMode;
        modeSelect.append(opt);
      }
      modeSelect.value = this._selectedCastMode;
      modeSelect.disabled = !canMutateCapture;
      modeSelect.addEventListener('change', () => {
        this._selectedCastMode = modeSelect.value;
      });

      castRow.append(entitySelect, modeSelect);
      castGroup.append(
        castRow,
        makeActionBtn({
          actionId: 'pin-cast',
          iconName: 'cast',
          text: 'Pin Captured Frame to Cast Entity',
          disabled: !canMutateCapture,
          title: unrenderedHint || 'Capture playhead frame into @imageN and attach to the chosen Cast entity look or portrait',
          onClick: () => this._runAction('Pinning captured frame to Cast…', async () => {
            const chosenMode = modeSelect.value || this._selectedCastMode;
            const res = await pinFrameToCastEntity(editor, match, {
              entityId: entitySelect.value || this._selectedCastId,
              mode: chosenMode === 'portrait' ? 'portrait' : 'look',
              fromScope: chosenMode === 'look_next' ? 'next' : 'current',
              fetchImpl: this.fetchImpl,
            });
            this._setStatus('ok', res.note);
            return res;
          }),
        }),
      );
    }

    // Group 4: Set as Next Clip's First Frame (or Current Clip First/Last Guide)
    const guideGroup = el('div', 'h3cfc-group');
    guideGroup.append(el('span', 'h3cfc-label', 'Set as Clip Frame Guide'));
    const contextFrames = editor?.host?.context?.() ?? 39;
    const guideOptions = editor && captureTarget
      ? resolveGuideCaptureTargets(editor.state, captureTarget.boxIndex, { context: contextFrames })
      : [];
    if (guideOptions.length && !guideOptions.some((g) => g.id === this._selectedGuideDest)) {
      this._selectedGuideDest = guideOptions[0].id;
    }
    const guideSelect = el('select', 'h3cfc-select');
    guideSelect.setAttribute('aria-label', 'Frame guide target');
    guideSelect.dataset.captureSelect = 'guide-target';
    if (!guideOptions.length) {
      const opt = el('option', null, 'Next clip · First frame');
      opt.value = 'next_first';
      guideSelect.append(opt);
    } else {
      for (const item of guideOptions) {
        const opt = el('option', null, item.label);
        opt.value = item.id;
        opt.disabled = Boolean(item.disabled);
        opt.selected = item.id === this._selectedGuideDest;
        guideSelect.append(opt);
      }
      guideSelect.value = this._selectedGuideDest;
    }
    guideSelect.disabled = !canMutateCapture || !guideOptions.length;
    guideSelect.addEventListener('change', () => {
      this._selectedGuideDest = guideSelect.value;
    });

    guideGroup.append(
      guideSelect,
      makeActionBtn({
        actionId: 'set-guide',
        iconName: 'image',
        text: 'Set Captured Frame as Guide',
        disabled: !canMutateCapture || !guideOptions.length,
        title: unrenderedHint || 'Extract, pin, and wire this exact frame into the chosen clip guide slot',
        onClick: () => this._runAction('Setting captured frame as clip guide…', async () => {
          const dest = guideSelect.value || this._selectedGuideDest;
          const res = await setFrameAsClipGuide(editor, match, {
            destination: dest,
            fetchImpl: this.fetchImpl,
          });
          this._setStatus('ok', `Set ${res.label} from Clip ${captureTarget.clipNumber} f${res.frame}.`);
          return res;
        }),
      }),
    );

    const children = [head, targetCard, matchGroup, quickGroup, castGroup, guideGroup];
    if (this.statusText) {
      const statusCls = this.statusKind === 'error'
        ? 'h3cfc-status is-error'
        : this.statusKind === 'busy'
          ? 'h3cfc-status is-busy'
          : 'h3cfc-status';
      const statusEl = el('p', statusCls, this.statusText);
      statusEl.setAttribute('role', this.statusKind === 'error' ? 'alert' : 'status');
      children.push(statusEl);
    }
    pop.replaceChildren(...children);
    if (hadFocusInside) {
      let nextFocus = null;
      if (prevWasClose) {
        nextFocus = closeBtn;
      } else if (prevActionId) {
        nextFocus = findDescendant(pop, (n) => n.dataset?.captureAction === prevActionId && !n.disabled);
      } else if (prevSelectId) {
        nextFocus = findDescendant(pop, (n) => n.dataset?.captureSelect === prevSelectId && !n.disabled);
      }
      if (!nextFocus) {
        nextFocus = findDescendant(pop, (n) => n.tagName === 'BUTTON' && !n.disabled && !n.classList?.contains?.('h3cfc-close')) ?? pop;
      }
      nextFocus?.focus?.({ preventScroll: true });
    }
  }
}

export function openSequencePlayerFrameCapture(player, trigger = null) {
  if (!player) return null;
  let ctrl = sequenceControllerByPlayer.get(player);
  if (!ctrl) {
    ctrl = new FrameCaptureController({ sequencePlayer: player });
    sequenceControllerByPlayer.set(player, ctrl);
  }
  ctrl.toggle(trigger ?? player.root);
  return ctrl;
}

export function closeSequencePlayerFrameCapture(player) {
  const ctrl = player ? sequenceControllerByPlayer.get(player) : null;
  ctrl?.close({ restoreFocus: false });
}
