// Pure JS batch render step resolver (mirroring h3_continuity/batch_plan.py:resolve_steps)
// and native <dialog class="h3cb-batch-dialog"> review modal.
// No ComfyUI imports so Node tests run directly with tests/web/fake_dom.mjs.
import { createLiveAnnouncer } from './h3c_a11y.mjs?v=07682f0adb7b';
import {ensureFocusStyle} from './h3c_dom.mjs?v=59dbfd6fe908';
import {openAccessibleModalDialog} from './h3c_focus_trap.mjs?v=b350e23a78be';
import {ensureThemeStyle} from './h3c_theme.mjs?v=51de5e61ad5a';
import {loadRenderStepTiming} from './h3c_render_watch.mjs?v=d0f0d995ed54';
import {
  canAutoFetchVram,
  createVramMeter,
  fetchVramEstimate,
  findShortenableClips,
  formatRenderEta,
  lowerClipDurationsInTimeline,
  releaseLocalLlm,
} from './h3c_vram_meter.mjs?v=9afc02af5723';

import {
  ensureContinuityPreflightStyle,
  runContinuityPreflight,
  applyContinuityAutoFixes,
  filterStaticPreflightWarnings,
  createContinuityPreflightPanel,
} from './h3c_continuity_preflight.mjs?v=38d2716a8115';

const STYLE_ID = 'h3cb-batch-style';
const AUTO_LAYER_STATUSES = new Set(['pending', 'waiting', 'next']);
const ORDER_PREVIEW_LIMIT = 12;
let dialogSeq = 0;

const CSS = `
.h3cb-batch-dialog:not([open]) { display: none; }
.h3cb-batch-dialog[open] {
  position: fixed; inset: 0; margin: auto; padding: 0;
  width: min(640px, calc(100vw - 32px)); max-width: calc(100vw - 32px);
  max-height: min(680px, 84dvh);
  display: flex; flex-direction: column; overflow: hidden;
  background: var(--h3c-surface, #1d2027); color: var(--h3c-text, #dfe3ea);
  border: 1px solid var(--h3c-border-strong, #414754); border-radius: var(--h3c-dialog-radius, 12px);
  font: 14px/1.45 system-ui, sans-serif;
  box-shadow: var(--h3c-dialog-shadow, 0 20px 60px rgba(0, 0, 0, 0.6));
  z-index: 1600;
}
.h3cb-batch-dialog:modal { overscroll-behavior: contain; }
.h3cb-batch-dialog::backdrop {
  background: var(--h3c-backdrop, rgba(10, 14, 21, 0.75));
  backdrop-filter: var(--h3c-backdrop-blur, blur(2px));
  overflow: hidden;
  overscroll-behavior: contain;
}
.h3cb-batch-dialog * { box-sizing: border-box; }
.h3cb-batch-dialog [hidden] { display: none !important; }

.h3cb-head {
  flex: 0 0 auto; display: flex; align-items: flex-start; justify-content: space-between; gap: 12px;
  padding: 14px 18px; border-bottom: 1px solid var(--h3c-border-strong, #414754); background: var(--h3c-surface, #1d2027);
}
.h3cb-title { margin: 0; font-size: 16px; font-weight: 600; line-height: 1.3; color: var(--h3c-text-strong, #f0f3f8); }
.h3cb-subtitle { margin: 3px 0 0; font-size: 12px; color: var(--h3b-muted, #aab1bd); }
.h3cb-close {
  flex: 0 0 auto; min-width: 30px; min-height: 30px; padding: 0 6px;
  border: 1px solid transparent; border-radius: var(--h3c-control-radius, 6px);
  background: transparent; color: var(--h3b-muted, #aab1bd); font-size: 18px; line-height: 1; cursor: pointer;
}
.h3cb-close:hover { background: var(--h3b-hover, #2e343f); border-color: transparent; color: var(--h3c-text-strong, #f0f3f8); }
.h3cb-close:focus-visible { outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color, #8fbcff); outline-offset: var(--h3c-focus-offset, 1px); }

.h3cb-selbar {
  flex: 0 0 auto; display: flex; align-items: center; gap: 10px;
  padding: 8px 16px; border-bottom: 1px solid #2c313c; background: #1a1c22; font-size: 12px;
}
.h3cb-link {
  padding: 0; border: 0; background: transparent; color: #8fbcff;
  font: 500 12px/1.3 system-ui, sans-serif; cursor: pointer;
}
.h3cb-link:hover { text-decoration: underline; }
.h3cb-link:focus-visible { outline: 2px solid #8fbcff; outline-offset: 2px; border-radius: 2px; }

.h3cb-body {
  flex: 1 1 auto; min-height: 0; overflow-y: auto;
  display: flex; flex-direction: column; gap: 10px; padding: 12px 16px;
}
.h3cb-list { display: flex; flex-direction: column; gap: 6px; }
.h3cb-item {
  display: flex; flex-direction: column; gap: 4px;
  padding: 8px 10px; border: 1px solid #2c313c; border-radius: 6px; background: #15171c;
}
.h3cb-item-row { display: flex; align-items: flex-start; gap: 8px; cursor: pointer; }
.h3cb-item-row input[type="checkbox"] { margin: 3px 0 0; accent-color: var(--h3b-accent); flex: 0 0 auto; }
.h3cb-item-row input[type="checkbox"]:disabled { cursor: default; }
.h3cb-item-row:has(input:disabled) { cursor: default; }
.h3cb-item-main { flex: 1 1 auto; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
.h3cb-item-top { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.h3cb-item-label { font-weight: 600; color: #dfe3ea; }
.h3cb-item-cost { margin-left: auto; font-size: 11px; color: #aab1bd; white-space: nowrap; font-variant-numeric: tabular-nums; }
.h3cb-item-reason { font-size: 12px; color: #aab1bd; }
.h3cb-badge {
  display: inline-flex; align-items: center; padding: 1px 6px; border-radius: 4px;
  font-size: 11px; font-weight: 500; line-height: 1.4; white-space: nowrap;
  border: 1px solid rgba(240, 196, 122, 0.35); background: rgba(240, 196, 122, 0.12); color: #f0c47a;
}
.h3cb-badge-lock {
  border-color: rgba(143, 188, 255, 0.35); background: rgba(61, 107, 184, 0.18); color: #b7d2ff;
}
.h3cb-badge-extend {
  border-color: rgba(82, 196, 138, 0.45); background: rgba(46, 132, 92, 0.2); color: #9ee6bf;
}
.h3cb-subrow {
  margin-left: 24px; font-size: 12px; color: #aab1bd;
  padding-left: 8px; border-left: 2px solid #2c313c;
}
.h3cb-soft-hint { margin-left: 24px; font-size: 12px; color: #f0c47a; }
.h3cb-extra-deps {
  display: flex; flex-direction: column; gap: 4px;
  padding: 6px 10px; border: 1px dashed #2c313c; border-radius: 6px; background: #181b21;
}
.h3cb-extra-deps .h3cb-subrow { margin-left: 0; }
.h3cb-notice {
  padding: 8px 10px; border: 1px solid rgba(240, 196, 122, 0.4); border-radius: 6px;
  background: rgba(240, 196, 122, 0.1); color: #f0c47a; font-size: 12px;
}

.h3cb-summary {
  flex: 0 0 auto; display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
  padding: 8px 16px; border-top: 1px solid #2c313c; background: #181b21;
  font-size: 12px; font-weight: 500; color: #dfe3ea; font-variant-numeric: tabular-nums;
}
.h3cb-summary-meta { color: #aab1bd; font-weight: 400; }
.h3cb-vram-slot {
  flex: 0 0 auto; padding: 8px 16px; border-top: 1px solid var(--h3c-border); background: var(--h3c-surface-low);
}
.h3cb-order {
  flex: 0 0 auto; display: flex; flex-direction: column; gap: 6px;
  padding: 10px 16px; border-top: 1px solid #2c313c; background: #15171c;
}
.h3cb-order-label { font-size: 11px; font-weight: 600; letter-spacing: 0.04em; text-transform: uppercase; color: #aab1bd; }
.h3cb-order-strip { display: flex; align-items: center; gap: 4px 6px; flex-wrap: wrap; font-size: 12px; }
.h3cb-chip {
  padding: 2px 7px; border-radius: 4px; border: 1px solid #2c313c; background: #1d2027; color: #dfe3ea;
  white-space: nowrap;
}
.h3cb-chip-outdated { border-color: rgba(240, 196, 122, 0.45); color: #f0c47a; }
.h3cb-chip-rerender { border-color: rgba(143, 188, 255, 0.45); color: #b7d2ff; }
.h3cb-chip-forced { border-color: rgba(61, 107, 184, 0.55); color: #b7d2ff; }
.h3cb-chip-new { border-color: #3f4756; color: #dfe3ea; }
.h3cb-arrow { color: #6e7685; user-select: none; }
.h3cb-more {
  padding: 2px 7px; border-radius: 4px; border: 1px solid #2c313c; background: #252a33; color: #8fbcff;
  font: 500 12px/1.25 system-ui, sans-serif; cursor: pointer;
}
.h3cb-more:hover { background: #2e343f; }
.h3cb-order-empty { font-size: 12px; color: #aab1bd; }
.h3cb-empty-note {
  padding: 8px 10px; border: 1px solid #2c313c; border-radius: 6px;
  background: #15171c; color: #aab1bd; font-size: 12px;
}
.h3cb-options {
  flex: 0 0 auto; display: flex; align-items: center; gap: 8px;
  padding: 8px 16px; border-top: 1px solid #2c313c; background: #1a1c22; font-size: 12px;
}
.h3cb-option {
  display: inline-flex; align-items: center; gap: 7px; cursor: pointer; color: #dfe3ea;
}
.h3cb-option input[type="checkbox"] { margin: 0; accent-color: var(--h3b-accent); flex: 0 0 auto; }
.h3cb-option-hint { color: var(--h3b-muted, #aab1bd); }

.h3cb-foot {
  flex: 0 0 auto; display: flex; align-items: center; justify-content: flex-end; gap: 8px; flex-wrap: wrap;
  padding: 12px 18px; border-top: 1px solid var(--h3c-border-strong, #414754); background: var(--h3c-surface-low, #181c23);
}
.h3cb-btn {
  display: inline-flex; align-items: center; justify-content: center;
  min-height: 32px; padding: 5px 12px; border-radius: var(--h3c-control-radius, 6px);
  border: 1px solid var(--h3b-line, #3a414d); background: var(--h3b-bg, #252a33); color: var(--h3b-text, #dfe3ea);
  font: 500 13px/1.25 system-ui, sans-serif; cursor: pointer; white-space: nowrap;
}
.h3cb-btn:hover:not(:disabled) { background: var(--h3b-hover, #2e343f); border-color: var(--h3b-hover-line, #4b5363); }
.h3cb-btn:focus-visible { outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color, #8fbcff); outline-offset: var(--h3c-focus-offset, 1px); }
.h3cb-btn:disabled { opacity: 0.45; cursor: default; }
.h3cb-btn-primary { background: var(--h3b-accent, #3d6bb8); border-color: var(--h3b-accent-line, #5283d6); color: #fff; }
.h3cb-btn-primary:hover:not(:disabled) { background: var(--h3b-accent-hover, #335ea6); border-color: var(--h3b-accent-hover-line, #6b97e0); }
`;

const DEFAULT_FPS = 24;

function positiveInt(value) {
  const n = Number(value);
  return Number.isFinite(n) && n > 0 ? Math.round(n) : null;
}

export function formatBatchDuration(seconds) {
  const sec = Number(seconds);
  if (!Number.isFinite(sec) || sec <= 0) return '0.0s';
  if (sec < 60) return `${sec.toFixed(1)}s`;
  const mins = Math.floor(sec / 60);
  const rem = sec - mins * 60;
  return `${mins}m ${rem.toFixed(1)}s`;
}

export function itemFrameCount(item, plan) {
  if (!item || typeof item !== 'object') return null;
  const direct = positiveInt(item.frames);
  if (direct != null) return direct;
  const boxMeta = plan?.box_meta ?? {};
  if (item.kind === 'box') {
    return positiveInt(boxMeta[item.id]?.frames);
  }
  if (item.kind === 'layer') {
    return positiveInt(boxMeta[item.box_id]?.frames);
  }
  if (item.kind === 'bridge') {
    const bridge = (plan?.bridges_meta ?? []).find((b) => b && b.id === item.id);
    return positiveInt(bridge?.frames);
  }
  return null;
}

export function summarizeBatchWorkload(plan, steps = []) {
  const list = Array.isArray(steps) ? steps : [];
  const rawFps = Number(plan?.fps);
  const fps = Number.isFinite(rawFps) && rawFps > 0 ? rawFps : DEFAULT_FPS;
  let totalFrames = 0;
  let knownFrameSteps = 0;
  for (const step of list) {
    const frames = itemFrameCount(step, plan);
    if (frames != null) {
      totalFrames += frames;
      knownFrameSteps += 1;
    }
  }
  return {
    stepCount: list.length,
    totalFrames,
    knownFrameSteps,
    fps,
    totalSeconds: totalFrames > 0 ? totalFrames / fps : 0,
  };
}

function formatItemCost(frames, fps) {
  if (frames == null || frames <= 0) return '';
  const unit = frames === 1 ? 'frame' : 'frames';
  return `${frames} ${unit} · ${formatBatchDuration(frames / fps)}`;
}

function ensureStyle() {
  ensureFocusStyle();
  ensureThemeStyle();
  if (typeof document === 'undefined' || !document.head || document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

function el(tag, className = '', text = '') {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

function expandBoxes(order, boxMeta, seedBoxes, {includeSoft = true, selectableDone = false} = {}) {
  const included = new Set(seedBoxes);
  const hardReasons = {};
  const autoDeps = {};
  let changed = true;
  while (changed) {
    changed = false;
    for (const boxId of order) {
      if (!included.has(boxId)) continue;
      const meta = boxMeta[boxId];
      if (!meta) continue;
      if (meta.incompatible_rebuild) {
        for (const depId of meta.required_continuations ?? []) {
          if (!Object.hasOwn(boxMeta, depId)) continue;
          if (!Object.hasOwn(hardReasons, depId)) {
            hardReasons[depId] = {
              direction: 'downstream',
              caused_by_id: boxId,
              caused_by_number: meta.number,
              reason: meta.incompatible_reason ?? '',
            };
          }
          if (!included.has(depId)) {
            included.add(depId);
            changed = true;
          }
        }
      }
      for (const pre of meta.upstream_prerequisites ?? []) {
        const preId = pre.id;
        if (!Object.hasOwn(boxMeta, preId)) continue;
        if (!Object.hasOwn(hardReasons, preId)) {
          hardReasons[preId] = {
            direction: 'upstream',
            caused_by_id: boxId,
            caused_by_number: meta.number,
            reason: pre.reason ?? '',
          };
        }
        if (!included.has(preId)) {
          included.add(preId);
          changed = true;
        }
      }
      if (includeSoft && !selectableDone) {
        for (const dep of meta.memory_loop_dependents ?? []) {
          const depId = dep.id;
          const depMeta = boxMeta[depId];
          if (!depMeta || depMeta.status !== 'done') continue;
          if (!Object.hasOwn(autoDeps, depId)) {
            autoDeps[depId] = {
              caused_by_id: boxId,
              caused_by_number: meta.number,
              kind: dep.kind ?? '',
              reason: dep.reason ?? '',
            };
          }
          if (!included.has(depId)) {
            included.add(depId);
            changed = true;
          }
        }
      }
    }
  }
  return {included, hardReasons, autoDeps};
}

export function resolveBatchSteps(
  plan,
  selectedKeys,
  {selectableDone = false, includeRenderedBridges = false, selectableBridges = false} = {},
) {
  const order = plan?.order ?? [];
  const boxMeta = plan?.box_meta ?? {};
  const layersMeta = plan?.layers_meta ?? [];
  const bridgesMeta = plan?.bridges_meta ?? [];
  const selected = new Set(selectedKeys ?? []);

  const unrenderedSeeds = new Set();
  const userSelectedBoxes = new Set();
  for (const [boxId, meta] of Object.entries(boxMeta)) {
    if (meta?.status === 'pending') unrenderedSeeds.add(boxId);
    else if ((meta?.status === 'outdated' || meta?.status === 'done') && selected.has(`box:${boxId}`)) {
      userSelectedBoxes.add(boxId);
    }
  }

  const {included: includedBoxes, hardReasons: fullHard, autoDeps: fullAuto} = expandBoxes(
    order,
    boxMeta,
    new Set([...unrenderedSeeds, ...userSelectedBoxes]),
    {includeSoft: true, selectableDone},
  );
  const {included: unrenderedInc} = expandBoxes(
    order,
    boxMeta,
    unrenderedSeeds,
    {includeSoft: true, selectableDone},
  );
  const reach = new Map();

  const mutualGroupFor = (boxId) => {
    if (!userSelectedBoxes.has(boxId)) return [];
    if (!reach.size) {
      for (const sid of userSelectedBoxes) {
        reach.set(sid, expandBoxes(order, boxMeta, new Set([sid]), {includeSoft: true, selectableDone}).included);
      }
    }
    const group = order.filter((otherId) =>
      userSelectedBoxes.has(otherId)
      && reach.get(otherId)?.has(boxId)
      && reach.get(boxId)?.has(otherId));
    return group.length >= 2 ? group : [];
  };

  const lockedRequired = {};
  for (const boxId of order) {
    const meta = boxMeta[boxId];
    if (!meta) continue;
    let reasonInfo = null;
    const isSelectable = meta.status === 'outdated' || (selectableDone && meta.status === 'done');
    if (isSelectable) {
      const without = new Set(userSelectedBoxes);
      without.delete(boxId);
      const {included: withoutInc, hardReasons: withoutHard} = expandBoxes(
        order,
        boxMeta,
        new Set([...unrenderedSeeds, ...without]),
        {includeSoft: true, selectableDone},
      );
      if (withoutInc.has(boxId) && Object.hasOwn(withoutHard, boxId)) {
        reasonInfo = withoutHard[boxId];
      }
    } else if (meta.status === 'done' && Object.hasOwn(fullHard, boxId)) {
      reasonInfo = fullHard[boxId];
    }
    if (reasonInfo !== null) {
      const byUnrendered = unrenderedInc.has(boxId);
      let group = byUnrendered ? [] : mutualGroupFor(boxId);
      if (group.length) {
        const groupSet = new Set(group);
        const outsideSeeds = new Set(unrenderedSeeds);
        for (const sid of userSelectedBoxes) {
          if (!groupSet.has(sid)) outsideSeeds.add(sid);
        }
        const {included: outsideInc, hardReasons: outsideHard} = expandBoxes(
          order,
          boxMeta,
          outsideSeeds,
          {includeSoft: true, selectableDone},
        );
        if (outsideInc.has(boxId)) {
          group = [];
          let outsideReason = outsideHard[boxId] ?? null;
          if (outsideReason !== null) {
            const seenCause = new Set([boxId]);
            while (groupSet.has(outsideReason.caused_by_id) && !seenCause.has(outsideReason.caused_by_id)) {
              const nxt = outsideHard[outsideReason.caused_by_id];
              if (!nxt) break;
              seenCause.add(outsideReason.caused_by_id);
              outsideReason = nxt;
            }
            reasonInfo = outsideReason;
          }
        }
      }
      lockedRequired[boxId] = {
        ...reasonInfo,
        by_unrendered: byUnrendered,
        mutual_group: group,
      };
    }
  }

  const autoDependents = {};
  for (const [boxId, info] of Object.entries(fullAuto)) {
    if (includedBoxes.has(boxId) && !Object.hasOwn(lockedRequired, boxId) && boxMeta[boxId]?.status === 'done') {
      autoDependents[boxId] = info;
    }
  }

  const softWarnings = {};
  for (const boxId of order) {
    if (!includedBoxes.has(boxId)) continue;
    const meta = boxMeta[boxId];
    if (!meta) continue;
    for (const dep of meta.memory_loop_dependents ?? []) {
      const depId = dep.id;
      const depMeta = boxMeta[depId];
      const depSelectable = depMeta && (depMeta.status === 'outdated' || (selectableDone && depMeta.status === 'done'));
      if (!depSelectable || includedBoxes.has(depId)) continue;
      if (!Object.hasOwn(softWarnings, depId)) {
        softWarnings[depId] = {
          caused_by_id: boxId,
          caused_by_number: meta.number,
          kind: dep.kind ?? '',
          reason: dep.reason ?? '',
          message: `May remain outdated after Clip ${meta.number} re-renders`,
        };
      }
    }
  }

  const {included: skipInc, hardReasons: skipHard} = expandBoxes(
    order,
    boxMeta,
    unrenderedSeeds,
    {includeSoft: false},
  );
  const blockers = [];
  for (const boxId of order) {
    if (skipInc.has(boxId) && !unrenderedSeeds.has(boxId) && boxMeta[boxId]?.status === 'outdated') {
      const info = skipHard[boxId] ?? {};
      const causedN = info.caused_by_number;
      const reason = info.reason || boxMeta[boxId]?.reason || '';
      const message = causedN != null && reason
        ? `Clip ${causedN} requires Clip ${boxMeta[boxId].number} to re-render first (${reason})`
        : `Clip ${boxMeta[boxId].number} must re-render first`;
      blockers.push({
        id: boxId,
        number: boxMeta[boxId].number,
        caused_by_id: info.caused_by_id ?? null,
        caused_by_number: causedN ?? null,
        reason,
        message,
      });
    }
  }

  const layersByBox = new Map();
  for (const layer of layersMeta) {
    if (!layersByBox.has(layer.box_id)) layersByBox.set(layer.box_id, []);
    layersByBox.get(layer.box_id).push(layer);
  }

  const steps = [];
  for (const boxId of order) {
    const meta = boxMeta[boxId];
    if (!meta) continue;
    if (includedBoxes.has(boxId)) {
      const unfreeze = Boolean(meta.following_id && includedBoxes.has(meta.following_id));
      const status = meta.status;
      let role;
      let reason;
      if (status === 'pending') {
        role = 'unrendered';
        reason = '';
      } else if (status === 'outdated') {
        if (Object.hasOwn(lockedRequired, boxId)) {
          role = 'forced_outdated';
          reason = lockedRequired[boxId].reason || meta.reason || '';
        } else {
          role = 'outdated';
          reason = meta.reason || '';
        }
      } else if (userSelectedBoxes.has(boxId) && !Object.hasOwn(lockedRequired, boxId)) {
        role = 'rerender';
        reason = '';
      } else {
        role = 'forced';
        reason = (lockedRequired[boxId] ?? autoDependents[boxId] ?? {}).reason || '';
      }
      steps.push({
        kind: 'box',
        id: boxId,
        number: meta.number,
        role,
        reason,
        unfreeze_ending: unfreeze,
      });
    }
    for (const layer of layersByBox.get(boxId) ?? []) {
      if (AUTO_LAYER_STATUSES.has(layer.status)) {
        if (meta.status !== 'pending' || includedBoxes.has(boxId)) {
          steps.push({
            kind: 'layer',
            id: layer.id,
            box_id: boxId,
            box_number: meta.number,
            label: layer.label,
            role: 'unrendered',
          });
        }
      } else if (layer.status === 'outdated' && selected.has(`layer:${layer.id}`)) {
        steps.push({
          kind: 'layer',
          id: layer.id,
          box_id: boxId,
          box_number: meta.number,
          label: layer.label,
          role: 'outdated',
        });
      } else if (layer.status === 'done' && selected.has(`layer:${layer.id}`)) {
        steps.push({
          kind: 'layer',
          id: layer.id,
          box_id: boxId,
          box_number: meta.number,
          label: layer.label,
          role: 'rerender',
        });
      }
    }
  }

  const affectedReplacements = [];
  for (const bridge of bridgesMeta) {
    const touchesIncluded = includedBoxes.has(bridge.id)
      || (bridge.prev_id != null && includedBoxes.has(bridge.prev_id));
    if (bridge.is_replacement) {
      if (bridge.can_auto_render) {
        steps.push({
          kind: 'bridge',
          id: bridge.id,
          number: bridge.number,
          mode: bridge.mode,
          role: 'unrendered',
        });
      } else if (touchesIncluded && bridge.has_selected_candidate) {
        affectedReplacements.push({
          id: bridge.id,
          number: bridge.number,
          mode: bridge.mode,
          prev_id: bridge.prev_id ?? null,
        });
      }
    } else if (bridge.can_auto_render) {
      steps.push({
        kind: 'bridge',
        id: bridge.id,
        number: bridge.number,
        mode: bridge.mode,
        role: 'unrendered',
      });
    } else if (bridge.status === 'done' && touchesIncluded) {
      steps.push({
        kind: 'bridge',
        id: bridge.id,
        number: bridge.number,
        mode: bridge.mode,
        role: 'affected',
      });
    } else if (bridge.status === 'done' && (selectableBridges ? selected.has(`bridge:${bridge.id}`) : includeRenderedBridges)) {
      steps.push({
        kind: 'bridge',
        id: bridge.id,
        number: bridge.number,
        mode: bridge.mode,
        role: 'rerender',
      });
    }
  }

  const last = steps.length - 1;
  for (let i = 0; i < steps.length; i += 1) {
    steps[i].defer_full_video = i < last;
  }

  return {
    steps,
    locked_required: lockedRequired,
    auto_dependents: autoDependents,
    skip_outdated_blocked: {blocked: blockers.length > 0, blockers},
    affected_replacements: affectedReplacements,
    unrendered_step_count: steps.filter((step) => step.role === 'unrendered').length,
    soft_warnings: softWarnings,
  };
}

function mutualPartnersFor(plan, boxId, {selectableDone = false} = {}) {
  const order = plan?.order ?? [];
  const boxMeta = plan?.box_meta ?? {};
  const isSelectable = (status) => status === 'outdated' || (selectableDone && status === 'done');
  if (!isSelectable(boxMeta[boxId]?.status)) return [];
  const startReach = expandBoxes(order, boxMeta, new Set([boxId]), {includeSoft: true, selectableDone}).included;
  const partners = [];
  for (const otherId of order) {
    if (otherId === boxId || !isSelectable(boxMeta[otherId]?.status)) continue;
    if (!startReach.has(otherId)) continue;
    const otherReach = expandBoxes(order, boxMeta, new Set([otherId]), {includeSoft: true, selectableDone}).included;
    if (otherReach.has(boxId)) partners.push(otherId);
  }
  return partners;
}

function formatStepText(step, boxMeta, bridgePrevById) {
  if (step.kind === 'box') {
    const base = `Clip ${step.number}`;
    if (step.role === 'unrendered') return `${base} (new)`;
    if (step.role === 'forced' || step.role === 'forced_outdated') return `${base} ↳`;
    return `${base} ⟳`;
  }
  if (step.kind === 'layer') {
    return `Clip ${step.box_number} · Video ${step.label}${step.role === 'outdated' || step.role === 'rerender' ? ' ⟳' : ' (new)'}`;
  }
  const prevId = bridgePrevById.get(step.id);
  const prevNum = prevId ? boxMeta[prevId]?.number : null;
  const base = prevNum != null ? `Bridge ${prevNum}→${step.number}` : `Bridge ${step.number}`;
  return step.role === 'affected' || step.role === 'rerender' ? `${base} ⟳` : base;
}

export function openBatchRenderDialog({
  plan,
  mode = 'outdated',
  initialSelectedIds = null,
  mount = typeof document !== 'undefined' ? document.body : null,
  opener = null,
  timeline = null,
  state = null,
  editor = null,
  context = null,
  history = null,
  undoStep = null,
  commit = null,
  onAutoFix = null,
  estimateVram = null,
  onVramMitigate = null,
  onTimelineMutated = null,
  releaseLocalLlm: releaseLocalLlmFn = null,
  promptGraph = null,
  timing = null,
  vaeChunking: initialVaeChunking = false,
  fetchImpl = null,
} = {}) {
  ensureStyle();
  ensureContinuityPreflightStyle();
  const isRerenderAll = mode === 'rerender_all';
  const isSelectedMode = mode === 'selected';
  const includeDone = isRerenderAll || isSelectedMode;
  const resolveOpts = includeDone ? {selectableDone: true, selectableBridges: true} : {};
  const order = plan?.order ?? [];
  const boxMeta = plan?.box_meta ?? {};
  const bridgePrevById = new Map((plan?.bridges_meta ?? []).map((b) => [b.id, b.prev_id ?? null]));
  const hasLiveTimeline = Boolean((editor?.state || state || timeline) && !editor?.readOnly?.length);
  const activeTimeline = editor?.state
    ?? state
    ?? timeline
    ?? (plan?.preflight_timeline ? structuredClone(plan.preflight_timeline) : null);
  const effectiveContext = context ?? editor?.host?.context?.() ?? activeTimeline?.context_frames ?? null;
  const autoFixHistory = [];
  const aggregatedAutoFix = () => (
    autoFixHistory.length > 0
      ? {applied: autoFixHistory.flatMap((entry) => entry.applied ?? [])}
      : null
  );
  let currentPreflight = null;
  let confirmRender = null;
  let currentVramEstimate = null;
  let vramLoading = false;
  let vramMitigationBusy = null;
  let vramMitigationError = '';
  const vaeChunking = Boolean(initialVaeChunking);
  let vramReqSeq = 0;
  let lastVramKey = '';
  let dialogSettled = false;
  const listedItems = [];
  const seenKeys = new Set();
  if (isSelectedMode) {
    const byKey = new Map();
    for (const item of [...(plan?.outdated_items ?? []), ...(plan?.rendered_items ?? [])]) {
      if (item?.key && !byKey.has(item.key)) byKey.set(item.key, item);
    }
    const orderIndex = new Map(order.map((id, idx) => [id, idx]));
    const sorted = [...byKey.values()].sort((a, b) => {
      const aId = a.kind === 'layer' ? a.box_id : a.id;
      const bId = b.kind === 'layer' ? b.box_id : b.id;
      const ai = orderIndex.get(aId) ?? Number.MAX_SAFE_INTEGER;
      const bi = orderIndex.get(bId) ?? Number.MAX_SAFE_INTEGER;
      if (ai !== bi) return ai - bi;
      if (a.kind === 'box' && b.kind !== 'box') return -1;
      if (b.kind === 'box' && a.kind !== 'box') return 1;
      return 0;
    });
    for (const item of sorted) {
      seenKeys.add(item.key);
      listedItems.push(item);
    }
  } else {
    const baseListedItems = isRerenderAll ? (plan?.rendered_items ?? []) : (plan?.outdated_items ?? []);
    for (const item of baseListedItems) {
      seenKeys.add(item.key);
      listedItems.push(item);
    }
  }
  if (includeDone) {
    for (const bridge of plan?.bridges_meta ?? []) {
      if (!bridge || bridge.is_replacement || bridge.status !== 'done') continue;
      const key = `bridge:${bridge.id}`;
      if (seenKeys.has(key)) continue;
      seenKeys.add(key);
      const prevNum = bridge.prev_id != null ? boxMeta[bridge.prev_id]?.number : null;
      listedItems.push({
        key,
        kind: 'bridge',
        id: bridge.id,
        prev_id: bridge.prev_id ?? null,
        number: bridge.number,
        label: prevNum != null ? `Bridge ${prevNum}→${bridge.number}` : `Bridge ${bridge.number}`,
        reason: '',
        deferred: false,
      });
    }
  }
  const initialSet = initialSelectedIds != null ? new Set(initialSelectedIds) : null;
  const selectedKeys = new Set();
  if (initialSet) {
    for (const item of listedItems) {
      if (item.kind === 'box' && (initialSet.has(item.id) || initialSet.has(item.key))) {
        selectedKeys.add(item.key);
      } else if (item.kind === 'layer' && (initialSet.has(item.box_id) || initialSet.has(item.id) || initialSet.has(item.key))) {
        selectedKeys.add(item.key);
      } else if (item.kind === 'bridge' && initialSet.has(item.key)) {
        selectedKeys.add(item.key);
      }
    }
  } else {
    for (const item of listedItems) selectedKeys.add(item.key);
  }
  let keepSeeds = isRerenderAll;
  let orderExpanded = false;
  let currentResolved = resolveBatchSteps(plan, selectedKeys, resolveOpts);

  const titleId = `h3cb-batch-title-${++dialogSeq}`;
  const dialog = el('dialog', 'h3cb-batch-dialog');
  dialog.tabIndex = -1;
  dialog.setAttribute('data-h3c-surface', '');
  dialog.setAttribute('aria-labelledby', titleId);
  dialog.setAttribute('closedby', 'any');

  const head = el('div', 'h3cb-head');
  const titleWrap = el('div');
  const titleText = isSelectedMode
    ? 'Render selected clips?'
    : isRerenderAll
      ? 'Re-render all clips?'
      : (plan?.unrendered_count ?? 0) > 0
        ? 'Include outdated clips in this batch?'
        : 'Re-render outdated clips?';
  const titleEl = el('h1', 'h3cb-title', titleText);
  titleEl.id = titleId;
  const subtitleEl = el(
    'p',
    'h3cb-subtitle',
    isSelectedMode
      ? 'Selected clips are pre-checked along with any required continuity dependencies. Adjust checkboxes before rendering.'
      : isRerenderAll
        ? 'Re-run rendered clips and video layers in order (for example, to apply a second pass). Uncheck any you want to skip.'
        : 'Choose which outdated clips and video layers to rebuild in render order.',
  );
  titleWrap.append(titleEl, subtitleEl);
  const closeBtn = el('button', 'h3cb-close', '×');
  closeBtn.type = 'button';
  closeBtn.setAttribute('aria-label', 'Close');
  head.append(titleWrap, closeBtn);

  let selBar = null;
  if (listedItems.length >= 2) {
    selBar = el('div', 'h3cb-selbar');
    const selectAllBtn = el('button', 'h3cb-link', 'Select all');
    selectAllBtn.type = 'button';
    selectAllBtn.addEventListener('click', () => {
      for (const item of listedItems) selectedKeys.add(item.key);
      render();
    });
    const selectNoneBtn = el('button', 'h3cb-link', 'Select none');
    selectNoneBtn.type = 'button';
    selectNoneBtn.addEventListener('click', () => {
      selectedKeys.clear();
      render();
    });
    selBar.append(selectAllBtn, selectNoneBtn);
  }

  const body = el('div', 'h3cb-body');
  const preflightPanel = createContinuityPreflightPanel({
    showVramMeter: false,
    onAutoFix: ({includeUpstream}) => {
      if (!activeTimeline) return;
      const fixRes = applyContinuityAutoFixes(activeTimeline, {
        plan,
        steps: currentResolved.steps,
        selectedKeys,
        contextFrames: effectiveContext,
        includeUpstream,
        mutateTimeline: hasLiveTimeline,
        editor,
        history,
        undoStep,
        commit,
      });
      if (fixRes.added_keys.length > 0) {
        for (const key of fixRes.added_keys) {
          selectedKeys.add(key);
          if (key.startsWith('box:')) {
            const boxId = key.slice(4);
            for (const partnerId of mutualPartnersFor(plan, boxId, resolveOpts)) {
              selectedKeys.add(`box:${partnerId}`);
            }
          }
        }
      }
      if (fixRes.applied.length > 0) {
        autoFixHistory.push(fixRes);
        if (fixRes.timeline_mutated) onTimelineMutated?.();
        onAutoFix?.(fixRes);
      }
      render();
      const focusTarget = (!preflightPanel.queueAnywayButton.hidden && !preflightPanel.queueAnywayButton.disabled)
        ? preflightPanel.queueAnywayButton
        : (!primaryBtn.disabled ? primaryBtn : preflightPanel.undoButton);
      focusTarget?.focus?.();
    },
    onUndoAutoFix: () => {
      if (!autoFixHistory.length) return;
      for (let i = autoFixHistory.length - 1; i >= 0; i -= 1) {
        autoFixHistory[i].undo?.();
      }
      autoFixHistory.length = 0;
      onTimelineMutated?.();
      render();
      void refreshVramEstimate({force: true});
      const focusTarget = (!preflightPanel.autoFixButton.hidden && !preflightPanel.autoFixButton.disabled)
        ? preflightPanel.autoFixButton
        : primaryBtn;
      focusTarget?.focus?.();
    },
    onQueueAnyway: () => {
      confirmRender?.();
    },
    onToggleIncludeUpstream: () => {
      render();
      preflightPanel.upstreamToggleButton?.focus?.();
    },
  });
  const listEl = el('div', 'h3cb-list');
  const extraDepsEl = el('div', 'h3cb-extra-deps');
  extraDepsEl.hidden = true;
  const noticeEl = el('div', 'h3cb-notice');
  noticeEl.hidden = true;
  body.append(preflightPanel.root, listEl, extraDepsEl, noticeEl);

  const optionsEl = el('div', 'h3cb-options');
  const keepLabel = el('label', 'h3cb-option');
  const keepCheckbox = el('input');
  keepCheckbox.type = 'checkbox';
  keepCheckbox.setAttribute('type', 'checkbox');
  keepCheckbox.dataset.option = 'keep-seeds';
  keepCheckbox.checked = keepSeeds;
  keepCheckbox.addEventListener('change', () => {
    keepSeeds = Boolean(keepCheckbox.checked);
  });
  keepLabel.append(
    keepCheckbox,
    el('span', '', 'Keep current seeds'),
    el(
      'span',
      'h3cb-option-hint',
      isRerenderAll
        ? '(recommended for H3 Disk Cache / 2nd pass)'
        : '(preserve existing clip & video layer seeds)',
    ),
  );
  optionsEl.append(keepLabel);

  const summaryEl = el('div', 'h3cb-summary');
  summaryEl.dataset.role = 'workload-summary';
  const summaryTextEl = el('span', 'h3cb-summary-text');
  const summaryEtaEl = el('span', 'h3cb-summary-meta');
  summaryEtaEl.dataset.role = 'workload-eta';
  summaryEtaEl.hidden = true;
  summaryEl.append(summaryTextEl, summaryEtaEl);

  const vramSlotEl = el('div', 'h3cb-vram-slot');
  vramSlotEl.hidden = true;
  const vramMeter = createVramMeter({
    onMitigate: (mitigationId) => {
      void handleVramMitigate(mitigationId);
    },
    onRetry: () => {
      void refreshVramEstimate({force: true});
    },
    onFocusFallback: () => {
      const target = !primaryBtn.disabled ? primaryBtn : cancelBtn;
      target?.focus?.();
    },
  });
  vramSlotEl.append(vramMeter.root);

  const orderEl = el('div', 'h3cb-order');
  const orderLabel = el('div', 'h3cb-order-label', 'Render order');
  const orderStrip = el('div', 'h3cb-order-strip');
  orderEl.append(orderLabel, orderStrip);

  const foot = el('div', 'h3cb-foot');
  const cancelBtn = el('button', 'h3cb-btn', 'Cancel');
  cancelBtn.type = 'button';
  const skipBtn = el('button', 'h3cb-btn');
  skipBtn.type = 'button';
  const primaryBtn = el('button', 'h3cb-btn h3cb-btn-primary');
  primaryBtn.type = 'button';
  primaryBtn.setAttribute('autofocus', '');
  foot.append(cancelBtn, skipBtn, primaryBtn);

  dialog.append(head, ...(selBar ? [selBar] : []), body, optionsEl, summaryEl, vramSlotEl, orderEl, foot);
  const announcer = createLiveAnnouncer({container: dialog});
  let hasRendered = false;
  let lastStatusAnnouncement = '';

  function computeBatchVramWorkload(steps, workload) {
    let maxClipFrames = 0;
    for (const step of steps) {
      const f = itemFrameCount(step, plan);
      if (f != null && f > maxClipFrames) maxClipFrames = f;
    }
    return {
      step_count: workload.stepCount,
      total_frames: workload.totalFrames,
      max_clip_frames: maxClipFrames,
      fps: workload.fps,
      is_video: true,
      vae_chunking: vaeChunking,
    };
  }

  function hasShortenableSelectedClip(steps) {
    if (!hasLiveTimeline || !Array.isArray(activeTimeline?.boxes)) return false;
    const selectedClipIds = steps
      .filter((s) => s && s.kind === 'box' && typeof s.id === 'string')
      .map((s) => s.id);
    return findShortenableClips(activeTimeline, {
      clipIds: selectedClipIds.length > 0 ? selectedClipIds : null,
      editor,
      contextFrames: effectiveContext,
    }).length > 0;
  }

  async function refreshVramEstimate({force = false} = {}) {
    const canFetch = typeof estimateVram === 'function' || canAutoFetchVram(fetchImpl);
    if (!canFetch || dialogSettled) return;
    const steps = currentResolved?.steps ?? [];
    const workload = summarizeBatchWorkload(plan, steps);
    const vramWorkload = computeBatchVramWorkload(steps, workload);
    const key = JSON.stringify(vramWorkload);
    if (!force && key === lastVramKey) return;
    lastVramKey = key;
    const reqId = ++vramReqSeq;
    vramLoading = true;
    updateVramDisplay(steps);
    try {
      const effectiveTiming = timing ?? loadRenderStepTiming();
      const payload = {
        prompt: promptGraph,
        workload: vramWorkload,
        timing: effectiveTiming,
      };
      const result = typeof estimateVram === 'function'
        ? await estimateVram(payload)
        : await fetchVramEstimate({...payload, fetchImpl});
      if (dialogSettled || reqId !== vramReqSeq) return;
      currentVramEstimate = result && typeof result === 'object' ? result : null;
    } catch {
      if (dialogSettled || reqId !== vramReqSeq) return;
      currentVramEstimate = {
        ok: false,
        telemetry_available: false,
        risk: 'unknown',
        risk_reason: 'GPU VRAM telemetry unavailable',
        estimate_unknown: true,
        local_llm_resident: false,
        estimated_duration_ms: null,
        mitigations: [],
      };
    } finally {
      if (!dialogSettled && reqId === vramReqSeq) {
        vramLoading = false;
        render();
      }
    }
  }

  function updateVramDisplay(steps) {
    const showVram = Boolean(currentVramEstimate || vramLoading);
    vramSlotEl.hidden = !showVram;
    vramMeter.update({
      estimate: currentVramEstimate,
      loading: vramLoading,
      busyMitigationId: vramMitigationBusy,
      vaeChunking,
      canLowerDuration: hasShortenableSelectedClip(steps),
      mitigationError: vramMitigationError,
    });
    if (showVram && currentVramEstimate) {
      summaryEtaEl.textContent = formatRenderEta(currentVramEstimate.estimated_duration_ms);
      summaryEtaEl.hidden = false;
    } else if (vramLoading) {
      summaryEtaEl.textContent = 'Estimating render time…';
      summaryEtaEl.hidden = false;
    } else {
      summaryEtaEl.textContent = '';
      summaryEtaEl.hidden = true;
    }
  }

  async function handleVramMitigate(mitigationId) {
    if (vramMitigationBusy || dialogSettled) return;
    if (mitigationId === 'enable_vae_chunking') return;
    vramMitigationBusy = mitigationId;
    vramMitigationError = '';
    updateVramDisplay(currentResolved?.steps ?? []);
    try {
      if (mitigationId === 'unload_local_llm') {
        const res = typeof onVramMitigate === 'function'
          ? await onVramMitigate({id: mitigationId})
          : (typeof releaseLocalLlmFn === 'function'
            ? await releaseLocalLlmFn()
            : await releaseLocalLlm({fetchImpl}));
        if (res && typeof res === 'object' && res.ok === false) {
          vramMitigationError = (typeof res.error === 'string' && res.error)
            ? res.error
            : 'Could not free the story model.';
          announcer.announce(vramMitigationError, {politeness: 'assertive', dedupe: false});
        } else {
          announcer.announce('Story model freed. Re-checking GPU memory.', {politeness: 'polite', dedupe: false});
        }
      } else if (mitigationId === 'lower_clip_duration') {
        if (hasLiveTimeline && activeTimeline) {
          const clipIds = (currentResolved?.steps ?? [])
            .filter((s) => s && s.kind === 'box' && typeof s.id === 'string')
            .map((s) => s.id);
          const lowerRes = lowerClipDurationsInTimeline(activeTimeline, {
            clipIds: clipIds.length > 0 ? clipIds : null,
            editor,
            history,
            undoStep,
            commit,
            contextFrames: effectiveContext,
          });
          if (lowerRes.mutated && lowerRes.applied.length > 0) {
            const prevBoxMeta = [];
            const prevListedItems = [];
            for (const entry of lowerRes.applied) {
              if (boxMeta[entry.clip_id]) {
                prevBoxMeta.push({id: entry.clip_id, meta: boxMeta[entry.clip_id]});
                boxMeta[entry.clip_id] = {...boxMeta[entry.clip_id], frames: entry.to};
              }
              for (let i = 0; i < listedItems.length; i += 1) {
                const item = listedItems[i];
                if (item && item.kind === 'box' && item.id === entry.clip_id) {
                  prevListedItems.push({index: i, frames: item.frames});
                  item.frames = entry.to;
                }
              }
            }
            const origUndo = lowerRes.undo;
            const wrappedRes = {
              ...lowerRes,
              undo: () => {
                const ok = origUndo();
                for (let i = prevBoxMeta.length - 1; i >= 0; i -= 1) {
                  boxMeta[prevBoxMeta[i].id] = prevBoxMeta[i].meta;
                }
                for (let i = prevListedItems.length - 1; i >= 0; i -= 1) {
                  listedItems[prevListedItems[i].index].frames = prevListedItems[i].frames;
                }
                return ok;
              },
            };
            autoFixHistory.push(wrappedRes);
            onTimelineMutated?.();
            onAutoFix?.(wrappedRes);
            const n = lowerRes.applied.length;
            announcer.announce(
              `Shortened ${n} ${n === 1 ? 'clip' : 'clips'} to reduce VRAM usage.`,
              {politeness: 'polite', dedupe: false},
            );
          }
        }
        await onVramMitigate?.({id: mitigationId});
      }
    } catch (err) {
      vramMitigationError = (err && typeof err.message === 'string' && err.message)
        ? err.message
        : 'VRAM mitigation failed.';
      announcer.announce(vramMitigationError, {politeness: 'assertive', dedupe: false});
    } finally {
      vramMitigationBusy = null;
      if (!dialogSettled) {
        await refreshVramEstimate({force: true});
      }
    }
  }

  function render(restoreKey = null) {
    currentResolved = resolveBatchSteps(plan, selectedKeys, resolveOpts);
    const {
      steps,
      locked_required: lockedRequired,
      auto_dependents: autoDependents,
      skip_outdated_blocked: skipBlocked,
      affected_replacements: affectedReplacements,
      unrendered_step_count: unrenderedStepCount,
      soft_warnings: softWarnings,
    } = currentResolved;

    const affectedBridgeIds = new Set(
      steps.filter((step) => step.kind === 'bridge' && step.role === 'affected').map((step) => step.id),
    );
    const shownSubRows = new Set();
    const checkboxesByKey = new Map();
    const rows = [];
    for (const item of listedItems) {
      const card = el('div', 'h3cb-item');
      const row = el('label', 'h3cb-item-row');
      const checkbox = el('input');
      checkbox.type = 'checkbox';
      checkbox.setAttribute('type', 'checkbox');
      checkbox.dataset.key = item.key;

      const lock = item.kind === 'box' && Object.hasOwn(lockedRequired, item.id)
        ? lockedRequired[item.id]
        : null;
      const isAffectedBridge = item.kind === 'bridge' && affectedBridgeIds.has(item.id);
      const isMutual = Boolean(lock && !lock.by_unrendered && lock.mutual_group?.length >= 2);
      const isHardLocked = Boolean((lock && !isMutual) || isAffectedBridge);
      const isChecked = Boolean(isHardLocked || isMutual || selectedKeys.has(item.key));

      checkbox.checked = isChecked;
      checkbox.disabled = isHardLocked;
      checkboxesByKey.set(item.key, checkbox);
      checkbox.addEventListener('change', () => {
        if (checkbox.checked) {
          selectedKeys.add(item.key);
          if (item.kind === 'box') {
            for (const partnerId of mutualPartnersFor(plan, item.id, resolveOpts)) {
              selectedKeys.add(`box:${partnerId}`);
            }
          }
        } else if (isMutual) {
          for (const groupId of lock.mutual_group) {
            selectedKeys.delete(`box:${groupId}`);
          }
        } else {
          selectedKeys.delete(item.key);
        }
        render(item.key);
      });

      const main = el('div', 'h3cb-item-main');
      const top = el('div', 'h3cb-item-top');
      top.append(el('span', 'h3cb-item-label', item.label));
      if (item.deferred) {
        top.append(el('span', 'h3cb-badge', 'Overlap checked on run'));
      }
      const geMeta = item.kind === 'box' ? (boxMeta[item.id]?.generative_extend ?? null) : null;
      if (geMeta) {
        const geDir = geMeta.direction === 'head' ? 'Head' : 'Tail';
        const geAdded = Number.isInteger(geMeta.generated_new_frames) ? geMeta.generated_new_frames : 0;
        const geFallback = Boolean(geMeta.fallback_full_render);
        const geText = geFallback
          ? `Extend ${geDir} +${geAdded}f · full render`
          : `Extend ${geDir} +${geAdded}f`;
        const geBadge = el('span', 'h3cb-badge h3cb-badge-extend', geText);
        geBadge.dataset.extendBadge = item.id;
        geBadge.title = geFallback
          ? `Pending generative ${geMeta.direction} extend (+${geAdded}f; prior latent unavailable, will run full render).`
          : `Pending generative ${geMeta.direction} extend (+${geAdded}f, anchor ${geMeta.anchor_context_frames ?? 39}f).`;
        top.append(geBadge);
      }
      if (isMutual) {
        const others = lock.mutual_group
          .filter((otherId) => otherId !== item.id)
          .map((otherId) => `Clip ${boxMeta[otherId]?.number ?? otherId}`);
        const badge = el('span', 'h3cb-badge h3cb-badge-lock', `Linked with ${others.join(', ')}`);
        if (lock.reason) badge.title = `${lock.reason} (unchecking removes all linked clips)`;
        top.append(badge);
      } else if (isHardLocked) {
        const lockLabel = isAffectedBridge
          ? 'Rebuilt with adjacent clip'
          : `Required by Clip ${lock.caused_by_number}`;
        const badge = el('span', 'h3cb-badge h3cb-badge-lock', lockLabel);
        if (lock?.reason) badge.title = lock.reason;
        top.append(badge);
      }
      const itemFrames = itemFrameCount(item, plan);
      const rawFps = Number(plan?.fps);
      const effectiveFps = Number.isFinite(rawFps) && rawFps > 0 ? rawFps : DEFAULT_FPS;
      const costText = formatItemCost(itemFrames, effectiveFps);
      if (costText) {
        top.append(el('span', 'h3cb-item-cost', costText));
      }
      main.append(top);
      if (item.reason) {
        main.append(el('div', 'h3cb-item-reason', item.reason));
      }
      row.append(checkbox, main);
      card.append(row);

      if (item.kind === 'box' && isChecked && !isRerenderAll) {
        for (const depId of order) {
          if (boxMeta[depId]?.status !== 'done') continue;
          if (Object.hasOwn(lockedRequired, depId) && lockedRequired[depId].caused_by_id === item.id) {
            const info = lockedRequired[depId];
            const suffix = info.reason ? ` — ${info.reason}` : '';
            card.append(el('div', 'h3cb-subrow', `↳ Also rebuilds Clip ${boxMeta[depId].number}${suffix}`));
            shownSubRows.add(depId);
          } else if (Object.hasOwn(autoDependents, depId) && autoDependents[depId].caused_by_id === item.id) {
            const info = autoDependents[depId];
            const suffix = info.reason ? ` — ${info.reason}` : '';
            card.append(el('div', 'h3cb-subrow', `↳ Also updates Clip ${boxMeta[depId].number}${suffix}`));
            shownSubRows.add(depId);
          }
        }
      } else if (item.kind === 'box' && !isChecked && Object.hasOwn(softWarnings, item.id)) {
        card.append(el('div', 'h3cb-soft-hint', softWarnings[item.id].message));
      }

      rows.push(card);
    }
    if (isRerenderAll && rows.length === 0 && steps.length > 0) {
      rows.push(el(
        'div',
        'h3cb-empty-note',
        `${steps.length} rendered ${steps.length === 1 ? 'bridge' : 'bridges'} will be re-rendered in order.`,
      ));
    }
    listEl.replaceChildren(...rows);

    const extraRows = [];
    if (!isRerenderAll) {
      for (const depId of order) {
        if (shownSubRows.has(depId) || boxMeta[depId]?.status !== 'done') continue;
        if (Object.hasOwn(lockedRequired, depId)) {
          const info = lockedRequired[depId];
          const suffix = info.reason ? ` — ${info.reason}` : '';
          extraRows.push(el('div', 'h3cb-subrow', `↳ Also rebuilds Clip ${boxMeta[depId].number}${suffix}`));
        } else if (Object.hasOwn(autoDependents, depId)) {
          const info = autoDependents[depId];
          const suffix = info.reason ? ` — ${info.reason}` : '';
          extraRows.push(el('div', 'h3cb-subrow', `↳ Also updates Clip ${boxMeta[depId].number}${suffix}`));
        }
      }
    }
    extraDepsEl.hidden = extraRows.length === 0;
    extraDepsEl.replaceChildren(...extraRows);

    if (affectedReplacements.length > 0) {
      const labels = affectedReplacements.map((rep) => `Clip ${rep.number}`).join(', ');
      const plural = affectedReplacements.length > 1;
      noticeEl.textContent = `Replacement bridge${plural ? 's' : ''} before ${labels} will not auto-rebuild — review candidates after this batch.`;
      noticeEl.hidden = false;
    } else {
      noticeEl.textContent = '';
      noticeEl.hidden = true;
    }

    const workload = summarizeBatchWorkload(plan, steps);
    if (workload.stepCount === 0) {
      summaryTextEl.textContent = '0 steps selected';
    } else {
      const stepLabel = `${workload.stepCount} ${workload.stepCount === 1 ? 'step' : 'steps'}`;
      if (workload.totalFrames > 0) {
        const frameUnit = workload.totalFrames === 1 ? 'frame' : 'frames';
        summaryTextEl.textContent = `${stepLabel} · ${workload.totalFrames} ${frameUnit} · ${formatBatchDuration(workload.totalSeconds)} video`;
      } else {
        summaryTextEl.textContent = stepLabel;
      }
    }

    const statusParts = [summaryTextEl.textContent];
    if (!extraDepsEl.hidden && extraRows.length > 0) {
      for (const row of extraRows) statusParts.push(row.textContent);
    }
    if (!noticeEl.hidden && noticeEl.textContent) {
      statusParts.push(noticeEl.textContent);
    }
    const statusAnnouncement = statusParts.filter(Boolean).join('. ');
    if (hasRendered && statusAnnouncement && statusAnnouncement !== lastStatusAnnouncement) {
      announcer.announce(statusAnnouncement, {politeness: 'polite', dedupe: true});
    }
    lastStatusAnnouncement = statusAnnouncement;
    hasRendered = true;

    const fullTexts = steps.map((step) => formatStepText(step, boxMeta, bridgePrevById));
    const stripNodes = [];
    if (!steps.length) {
      stripNodes.push(el('span', 'h3cb-order-empty', 'No clips selected.'));
    } else {
      const shownCount = orderExpanded || steps.length <= ORDER_PREVIEW_LIMIT ? steps.length : ORDER_PREVIEW_LIMIT;
      for (let i = 0; i < shownCount; i += 1) {
        if (i > 0) {
          const arrow = el('span', 'h3cb-arrow', '→');
          arrow.setAttribute('aria-hidden', 'true');
          stripNodes.push(arrow);
        }
        const step = steps[i];
        const chipClass = step.role === 'unrendered'
          ? 'h3cb-chip h3cb-chip-new'
          : step.role === 'rerender'
            ? 'h3cb-chip h3cb-chip-rerender'
            : (step.role === 'forced' || step.role === 'forced_outdated')
              ? 'h3cb-chip h3cb-chip-forced'
              : 'h3cb-chip h3cb-chip-outdated';
        stripNodes.push(el('span', chipClass, fullTexts[i]));
      }
      if (!orderExpanded && steps.length > ORDER_PREVIEW_LIMIT) {
        const moreBtn = el('button', 'h3cb-more', `+${steps.length - ORDER_PREVIEW_LIMIT} more`);
        moreBtn.type = 'button';
        moreBtn.title = fullTexts.join(' → ');
        moreBtn.addEventListener('click', () => {
          orderExpanded = true;
          render();
        });
        stripNodes.push(moreBtn);
      }
    }
    orderStrip.replaceChildren(...stripNodes);

    if (unrenderedStepCount > 0) {
      skipBtn.hidden = false;
      skipBtn.textContent = `Skip outdated (${unrenderedStepCount})`;
      skipBtn.disabled = Boolean(skipBlocked.blocked);
      skipBtn.title = skipBlocked.blocked
        ? skipBlocked.blockers.map((b) => b.message).join('; ')
        : 'Render only unrendered items and skip outdated clips';
      primaryBtn.textContent = `Render ${steps.length} in order`;
    } else {
      skipBtn.hidden = true;
      skipBtn.disabled = true;
      skipBtn.title = '';
      primaryBtn.textContent = `Re-render ${steps.length} in order`;
    }
    primaryBtn.disabled = steps.length === 0;

    if (activeTimeline) {
      currentPreflight = runContinuityPreflight(activeTimeline, {
        plan,
        steps,
        selectedKeys,
        contextFrames: effectiveContext,
        vramEstimate: currentVramEstimate,
      });
    } else if (Array.isArray(plan?.preflight_warnings)) {
      currentPreflight = filterStaticPreflightWarnings(plan.preflight_warnings, steps);
    } else {
      currentPreflight = null;
    }
    preflightPanel.update({
      report: currentPreflight,
      stepsCount: steps.length,
      lastAutoFix: aggregatedAutoFix(),
      canMutateTimeline: hasLiveTimeline,
    });
    updateVramDisplay(steps);
    void refreshVramEstimate();

    if (restoreKey) {
      checkboxesByKey.get(restoreKey)?.focus?.();
    }
  }

  render();

  return new Promise((resolve) => {
    let settled = false;
    let controller = null;
    const docRef = typeof document !== 'undefined' ? document : null;
    const winRef = typeof globalThis.window !== 'undefined' && globalThis.window !== docRef
      ? globalThis.window
      : null;
    const hasWinEvents = Boolean(
      winRef
      && typeof winRef.addEventListener === 'function'
      && typeof winRef.removeEventListener === 'function',
    );
    const hasDocEvents = Boolean(
      docRef
      && typeof docRef.addEventListener === 'function'
      && typeof docRef.removeEventListener === 'function',
    );
    const onCaptureKeyDown = (event) => {
      if (settled || !dialog.open) return;
      if (event.key === 'Escape') {
        event.preventDefault?.();
        event.stopPropagation?.();
        event.stopImmediatePropagation?.();
        finish({action: 'cancel'});
        return;
      }
      if (!dialog.contains(event.target)) {
        const keyLower = typeof event.key === 'string' ? event.key.toLowerCase() : '';
        if (
          event.key === ' '
          || event.key === 'Spacebar'
          || event.key === 'Backspace'
          || event.key === 'Delete'
          || ((event.ctrlKey || event.metaKey) && ['z', 'y', 'k', 's'].includes(keyLower))
        ) {
          event.preventDefault?.();
        }
        event.stopPropagation?.();
        event.stopImmediatePropagation?.();
        dialog.focus?.({preventScroll: true});
      }
    };
    const finish = (result) => {
      if (settled) return;
      settled = true;
      dialogSettled = true;
      if (hasWinEvents) winRef.removeEventListener('keydown', onCaptureKeyDown, true);
      if (hasDocEvents) docRef.removeEventListener('keydown', onCaptureKeyDown, true);
      announcer.destroy();
      dialog.returnValue = '';
      controller?.close({restoreFocus: true});
      resolve(result);
    };

    confirmRender = () => {
      if (primaryBtn.disabled || currentResolved.steps.length === 0) return;
      const summaryFix = aggregatedAutoFix();
      const autoFixMeta = summaryFix?.applied?.length
        ? {autoFixed: true, appliedFixes: summaryFix.applied}
        : {};
      const finalSteps = keepSeeds
        ? currentResolved.steps.map((step) => (
            step.kind === 'box' || step.kind === 'layer'
              ? {...step, keep_seed: true}
              : {...step}
          ))
        : currentResolved.steps;
      finish({
        action: 'render',
        steps: finalSteps,
        selectedKeys: new Set(selectedKeys),
        keepSeeds,
        ...autoFixMeta,
      });
    };

    closeBtn.addEventListener('click', () => finish({action: 'cancel'}));
    cancelBtn.addEventListener('click', () => finish({action: 'cancel'}));
    skipBtn.addEventListener('click', () => {
      if (!skipBtn.disabled) finish({action: 'skip_outdated'});
    });
    primaryBtn.addEventListener('click', () => {
      confirmRender();
    });

    if (hasWinEvents) winRef.addEventListener('keydown', onCaptureKeyDown, true);
    if (hasDocEvents) docRef.addEventListener('keydown', onCaptureKeyDown, true);
    controller = openAccessibleModalDialog(dialog, {
      mount,
      previousFocus: opener,
      initialFocus: () => (primaryBtn.disabled ? cancelBtn : primaryBtn),
      fallbackFocus: () => mount,
      stopKeydownPropagation: true,
      removeOnClose: true,
      onClose: () => finish({action: 'cancel'}),
    });
  });
}
