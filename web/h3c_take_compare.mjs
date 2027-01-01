// Frame-synchronized dual-<video> A/B Take Compare Modal supporting Clip takes, Bridge takes, and Patch takes.
// Modes: Side-by-Side (2-up), Interactive Split-Wipe (draggable vertical curtain), and Rapid A/B Flip (F / toggle),
// with optional Continuity Lead-In Audition ("Pre-roll last 1.0s of Clip N-1"), Audio Solo A / B / Mute, synchronous
// 1-frame stepping (',' / '.'), inline star rating, 1-click Use Take B, and Send Range [In, Out] to Comp.
import {ensureThemeStyle} from './h3c_theme.mjs?v=51de5e61ad5a';
import {createModalFocusManager} from './h3c_focus_trap.mjs?v=b350e23a78be';
import {
  isEditableTarget,
  loadShortcutPrefs,
  matchesAltShortcut,
  matchesCharacterShortcut,
  normalizeShortcutMode,
} from './h3c_shortcuts.mjs?v=170573f7fdcc';
import * as model from './h3c_timeline_model.mjs?v=70cf752b5ccc';
import * as tracks from './h3c_tracks.mjs?v=cb9837041661';
import {applyVideoPitchPreserve, clampPlaybackRate, createReverseVideoStepper} from './h3c_partial_video.mjs?v=d5fd500758ba';
import {setText} from './h3c_dom.mjs?v=59dbfd6fe908';
import {decorateIcon} from './h3c_icons.mjs?v=f6b3f1bd27c2';
import {seedValue} from './h3c_project.mjs?v=13b1a5354f5a';
import {commitWithUndoToast} from './h3c_history.mjs?v=94eea440a321';

export const COMPARE_MODES = ['side', 'wipe', 'flip'];
export const AUDIO_MODES = ['a', 'b', 'mute'];
export const DEFAULT_LEAD_IN_SEC = 1.0;

const STYLE_ID = 'h3ctcmp-style';
const DRIFT_TOLERANCE_SEC = 0.042;
const END_EPSILON_SEC = 0.012;

const CSS = `
.h3ctk-head .h3ctk-compare,
.h3cx-studio .h3ctk-head .h3ct-button.h3ctk-compare:not([role=tab]) {
  min-height: var(--h3c-target-min, 24px); padding: 2px 8px; font-size: 11px; border-radius: 5px; gap: 4px;
  background: var(--h3c-accent-surface); border-color: var(--h3b-pressed-line); color: var(--h3c-accent-text);
}
.h3ctk-head .h3ctk-compare:hover:not(:disabled),
.h3cx-studio .h3ctk-head .h3ct-button.h3ctk-compare:not([role=tab]):hover:not(:disabled) {
  background: var(--h3c-accent-surface-hover); border-color: var(--h3b-accent-line); color: var(--h3c-text-on-accent); filter: none;
}
.h3ctk-head .h3ctk-compare svg,
.h3cx-studio .h3ctk-head .h3ctk-compare svg { width: 13px; height: 13px; flex: 0 0 13px; }

.h3ctcmp-dialog:not([open]) { display: none; }
.h3ctcmp-dialog[open] {
  position: fixed; inset: 0; margin: auto; padding: 0;
  width: min(1240px, calc(100vw - 24px)); max-width: calc(100vw - 24px);
  height: min(840px, calc(100dvh - 24px)); max-height: calc(100dvh - 24px);
  display: flex; flex-direction: column; overflow: hidden;
  background: var(--h3c-surface); color: var(--h3c-text);
  border: 1px solid var(--h3c-border-strong); border-radius: var(--h3c-dialog-radius);
  font: 12px/1.35 system-ui, -apple-system, sans-serif;
  box-shadow: var(--h3c-dialog-shadow);
}
.h3ctcmp-dialog::backdrop { background: var(--h3c-backdrop); backdrop-filter: var(--h3c-backdrop-blur); }
.h3ctcmp-dialog * { box-sizing: border-box; }
.h3ctcmp-dialog [hidden] { display: none !important; }
.h3ctcmp-dialog .h3ci-sr {
  position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px;
  overflow: hidden; clip-path: inset(50%); white-space: nowrap;
}

.h3ctcmp-head {
  flex: 0 0 auto; display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  padding: 9px 12px; background: var(--h3c-surface-low); border-bottom: 1px solid var(--h3c-border);
}
.h3ctcmp-title-wrap { display: flex; align-items: center; gap: 8px; margin-right: auto; min-width: 0; }
.h3ctcmp-title { font-size: 13px; font-weight: 600; color: var(--h3c-text-strong); white-space: nowrap; }
.h3ctcmp-phase-pill {
  display: inline-flex; align-items: center; padding: 2px 8px; border-radius: 999px;
  font-size: 11px; font-weight: 600; background: var(--h3c-success-surface); border: 1px solid var(--h3c-success-border); color: var(--h3c-success-text);
  white-space: nowrap;
}
.h3ctcmp-phase-pill.is-leadin { background: var(--h3c-warning-surface); border-color: var(--h3c-warning-border); color: var(--h3c-warning-text); }

.h3ctcmp-modes {
  display: inline-flex; align-items: center; gap: var(--h3c-target-gap, 4px); padding: 2px;
  background: var(--h3c-surface-recessed); border: 1px solid var(--h3c-border); border-radius: var(--h3c-control-radius);
}
.h3ctcmp-btn {
  display: inline-flex; align-items: center; justify-content: center; gap: 5px;
  min-height: 28px; padding: 3px 9px; border-radius: 5px;
  border: 1px solid var(--h3b-line); background: var(--h3b-bg); color: var(--h3b-text);
  font: 500 12px/1.2 system-ui, sans-serif; cursor: pointer; white-space: nowrap;
  transition: background-color 0.12s ease, border-color 0.12s ease, color 0.12s ease;
}
.h3ctcmp-btn:hover:not(:disabled) { background: var(--h3b-hover); border-color: var(--h3b-hover-line); color: var(--h3c-text-strong); }
.h3ctcmp-btn:focus-visible { outline: var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset); }
.h3ctcmp-btn:disabled { opacity: 0.45; cursor: default; }
.h3ctcmp-btn svg { width: 14px; height: 14px; flex: 0 0 14px; }
.h3ctcmp-btn[aria-pressed="true"] {
  background: var(--h3b-pressed); border-color: var(--h3c-state-active-border); color: var(--h3c-accent-text);
}
.h3ctcmp-modes .h3ctcmp-btn { border-color: transparent; background: transparent; min-height: var(--h3c-target-min, 24px); padding: 2px 9px; }
.h3ctcmp-modes .h3ctcmp-btn[aria-pressed="true"] { background: var(--h3b-pressed); border-color: var(--h3c-state-active-border); color: var(--h3c-text-on-accent); }
.h3ctcmp-btn-primary { background: var(--h3b-accent); border-color: var(--h3b-accent-line); color: var(--h3c-text-on-accent); font-weight: 600; }
.h3ctcmp-btn-primary:hover:not(:disabled) { background: var(--h3b-accent-hover); border-color: var(--h3b-accent-hover-line); }
.h3ctcmp-btn-leadin[aria-pressed="true"] { background: var(--h3c-success-surface); border-color: var(--h3c-success-border); color: var(--h3c-success-text); }
.h3ctcmp-close { min-width: 28px; width: 28px; padding: 0; background: transparent; border-color: transparent; color: var(--h3b-muted); }

.h3ctcmp-selectors {
  flex: 0 0 auto; display: grid; grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  align-items: center; gap: 8px; padding: 8px 12px;
  background: var(--h3c-bg); border-bottom: 1px solid var(--h3c-border);
}
.h3ctcmp-slot {
  display: flex; align-items: center; gap: 7px; flex-wrap: wrap; min-width: 0;
  padding: 5px 8px; border-radius: var(--h3c-control-radius); background: var(--h3c-surface-card); border: 1px solid var(--h3c-border);
}
.h3ctcmp-slot-a { border-left: 3px solid var(--h3b-accent-line); }
.h3ctcmp-slot-b { border-left: 3px solid var(--h3c-badge-b-border); }
.h3ctcmp-badge {
  display: inline-flex; align-items: center; justify-content: center;
  min-width: 20px; height: 20px; padding: 0 6px; border-radius: 4px;
  font: 700 11px/1 ui-monospace, SFMono-Regular, Menlo, monospace;
}
.h3ctcmp-badge-a { background: var(--h3c-accent-surface); color: var(--h3c-accent-text); border: 1px solid var(--h3b-accent-line); }
.h3ctcmp-badge-b { background: var(--h3c-badge-b-surface); color: var(--h3c-badge-b-text); border: 1px solid var(--h3c-badge-b-border); }
.h3ctcmp-select {
  flex: 1 1 180px; min-width: 120px; min-height: 28px; padding: 2px 7px;
  border-radius: 5px; border: 1px solid var(--h3c-border-control); background: var(--h3c-surface-recessed); color: var(--h3c-text);
  font: 500 12px/1.3 system-ui, sans-serif; color-scheme: dark;
}
.h3ctcmp-slot-meta { font-size: 11px; color: var(--h3c-text-muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 100%; }
.h3ctcmp-stars { display: inline-flex; align-items: center; gap: var(--h3c-target-gap, 4px); margin-left: auto; }
.h3ctcmp-star {
  appearance: none; border: 0; background: transparent; padding: 0; margin: 0;
  min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); height: var(--h3c-target-min, 24px);
  display: inline-flex; align-items: center; justify-content: center;
  border-radius: 4px; font-size: 15px; line-height: 1; color: var(--h3c-text-muted); cursor: pointer;
}
.h3ctcmp-star[aria-pressed="true"] { color: var(--h3c-star-active); }
.h3ctcmp-star:hover:not(:disabled) { color: var(--h3c-star-hover); background: var(--h3c-surface-hover); }
.h3ctcmp-star:focus-visible { outline: var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset); }

.h3ctcmp-banner {
  flex: 0 0 auto; display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
  padding: 7px 12px; font-size: 12px; background: var(--h3c-surface-elevated); border-bottom: 1px solid var(--h3c-border-strong); color: var(--h3c-text);
}
.h3ctcmp-banner.is-warn { background: var(--h3c-warning-surface); border-bottom-color: var(--h3c-warning-border); color: var(--h3c-warning-text); }
.h3ctcmp-banner.is-error { background: var(--h3c-danger-surface); border-bottom-color: var(--h3c-danger-surface-border); color: var(--h3c-danger-text); }
.h3ctcmp-banner-actions { display: inline-flex; align-items: center; gap: 6px; }

.h3ctcmp-stage {
  position: relative; flex: 1 1 auto; min-width: 0; min-height: 180px;
  display: flex; flex-direction: column; background: var(--h3c-media-backdrop); overflow: hidden; user-select: none;
}
.h3ctcmp-viewport {
  position: relative; flex: 1 1 auto; width: 100%; height: 100%; min-height: 0; overflow: hidden;
}
.h3ctcmp-viewport[data-mode="side"] {
  display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 2px; background: var(--h3c-border);
}
.h3ctcmp-pane {
  position: relative; width: 100%; height: 100%; min-width: 0; min-height: 0;
  background: var(--h3c-media-backdrop); overflow: hidden;
}
.h3ctcmp-viewport[data-mode="wipe"] .h3ctcmp-pane,
.h3ctcmp-viewport[data-mode="flip"] .h3ctcmp-pane {
  position: absolute; inset: 0;
}
.h3ctcmp-viewport[data-mode="wipe"] { cursor: ew-resize; touch-action: none; }
.h3ctcmp-video, .h3ctcmp-lead-video {
  position: absolute; inset: 0; width: 100%; height: 100%;
  object-fit: contain; background: var(--h3c-media-backdrop); pointer-events: none;
}
.h3ctcmp-lead-wrap {
  position: absolute; inset: 0; z-index: 4; background: var(--h3c-media-backdrop); pointer-events: none;
}
.h3ctcmp-lead-tag {
  position: absolute; bottom: 10px; left: 50%; transform: translateX(-50%);
  padding: 3px 10px; border-radius: 999px; font-size: 11px; font-weight: 600;
  background: var(--h3c-warning-surface); border: 1px solid var(--h3c-warning-border); color: var(--h3c-warning-text);
  white-space: nowrap; z-index: 5;
}
.h3ctcmp-corner {
  position: absolute; top: 10px; z-index: 6; display: inline-flex; align-items: center; gap: 6px;
  padding: 3px 9px; border-radius: var(--h3c-control-radius); font-size: 11px; font-weight: 600;
  background: var(--h3c-overlay-scrim); border: 1px solid var(--h3c-border-strong); color: var(--h3c-text-strong);
  pointer-events: none; max-width: calc(100% - 20px); overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.h3ctcmp-corner-a { left: 10px; border-color: var(--h3b-accent-line); }
.h3ctcmp-corner-b { right: 10px; border-color: var(--h3c-badge-b-border); }
.h3ctcmp-viewport[data-mode="side"] .h3ctcmp-pane-b .h3ctcmp-corner-b { left: 10px; right: auto; }

.h3ctcmp-curtain {
  position: absolute; top: 0; bottom: 0; width: 2px; margin-left: -1px;
  background: var(--h3c-text-strong); box-shadow: 0 0 8px rgba(0, 0, 0, 0.85); z-index: 7; pointer-events: none;
}
.h3ctcmp-curtain-handle {
  position: absolute; top: 50%; left: 50%; transform: translate(-50%, -50%);
  width: 30px; height: 30px; border-radius: 50%;
  background: var(--h3c-accent-surface); border: 2px solid var(--h3c-text-strong); color: var(--h3c-text-on-accent);
  display: flex; align-items: center; justify-content: center;
  font-size: 12px; font-weight: 700; cursor: ew-resize; pointer-events: auto;
  box-shadow: 0 2px 10px rgba(0, 0, 0, 0.65);
}
.h3ctcmp-curtain-handle:focus-visible { outline: var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset: 2px; }
.h3ctcmp-stage-overlay-bar {
  position: absolute; bottom: 10px; left: 50%; transform: translateX(-50%); z-index: 8;
  display: inline-flex; align-items: center; gap: 8px; padding: 4px 10px; border-radius: 999px;
  background: var(--h3c-overlay-scrim); border: 1px solid var(--h3c-border-strong); color: var(--h3c-text); font-size: 11px;
}
.h3ctcmp-wipe-range { width: 130px; min-height: var(--h3c-target-min, 24px); accent-color: var(--h3b-accent); cursor: pointer; margin: 0; }

.h3ctcmp-footer {
  flex: 0 0 auto; display: flex; flex-direction: column; gap: 7px;
  padding: 8px 12px 10px; background: var(--h3c-surface-low); border-top: 1px solid var(--h3c-border);
}
.h3ctcmp-scrub-row {
  position: relative; display: flex; align-items: center; min-height: var(--h3c-target-min, 24px);
}
.h3ctcmp-range-fill {
  position: absolute; top: 7px; bottom: 7px; border-radius: 3px;
  background: var(--h3c-accent-surface-hover); border: 1px solid var(--h3b-accent-line);
  pointer-events: none; z-index: 1;
}
.h3ctcmp-cut-tick {
  position: absolute; top: 1px; bottom: 1px; width: 2px; transform: translateX(-1px);
  background: var(--h3c-warning-accent); z-index: 2; pointer-events: none;
}
.h3ctcmp-cut-label {
  position: absolute; top: -8px; left: 4px; font: 700 11px/1 ui-monospace, SFMono-Regular, monospace;
  color: var(--h3c-warning-text); letter-spacing: 0.04em; white-space: nowrap;
}
.h3ctcmp-scrubber {
  position: relative; z-index: 3; width: 100%; min-height: var(--h3c-target-min, 24px); margin: 0;
  accent-color: var(--h3b-accent); cursor: pointer;
}

.h3ctcmp-controls {
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
}
.h3ctcmp-group {
  display: inline-flex; align-items: center; gap: var(--h3c-target-gap, 4px); flex-wrap: wrap;
}
.h3ctcmp-group + .h3ctcmp-group {
  padding-left: 8px; border-left: 1px solid var(--h3c-border);
}
.h3ctcmp-decisions { margin-left: auto; }
.h3ctcmp-timecode {
  display: inline-flex; align-items: center; padding: 3px 8px; border-radius: 4px;
  background: var(--h3c-surface-recessed); border: 1px solid var(--h3c-border); color: var(--h3c-text);
  font: 500 11px/1.3 ui-monospace, SFMono-Regular, Menlo, monospace;
  font-variant-numeric: tabular-nums; white-space: nowrap;
}
.h3ctcmp-range-pill {
  display: inline-flex; align-items: center; gap: 4px; padding: 2px 6px; border-radius: 4px;
  background: var(--h3c-accent-surface); border: 1px solid var(--h3b-pressed-line); color: var(--h3c-accent-text);
  font: 500 11px/1.25 ui-monospace, SFMono-Regular, Menlo, monospace; white-space: nowrap;
}
.h3ctcmp-range-clear {
  appearance: none; border: 0; background: transparent; color: var(--h3c-accent-text);
  min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px);
  display: inline-flex; align-items: center; justify-content: center;
  cursor: pointer; padding: 0; font-size: 13px; line-height: 1; border-radius: 3px;
}
.h3ctcmp-range-clear:hover { background: var(--h3c-surface-hover); color: var(--h3c-text-on-accent); }

@media (max-width: 820px) {
  .h3ctcmp-selectors { grid-template-columns: minmax(0, 1fr); }
  .h3ctcmp-viewport[data-mode="side"] { grid-template-columns: minmax(0, 1fr); grid-template-rows: minmax(0, 1fr) minmax(0, 1fr); }
  .h3ctcmp-decisions { margin-left: 0; }
}
`;

export function injectTakeCompareStyle() {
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

function withIcon(node, name, label, options) {
  if (typeof document !== 'undefined' && typeof document.createElementNS === 'function') {
    const tip = node.title;
    decorateIcon(node, name, label, options);
    if (tip) node.title = tip;
  }
  return node;
}

function clamp(value, min, max) {
  return Math.max(min, Math.min(max, value));
}

const pad2 = (n) => String(Math.max(0, Math.floor(n))).padStart(2, '0');

const whenStamp = (created) => (typeof created === 'string' && created.length >= 16
  ? `${created.slice(5, 10)} ${created.slice(11, 16)}`
  : String(created || 'unknown time'));

const seedLabel = (seed) => (seedValue(seed) !== undefined ? `seed ${seed}` : 'no seed');

function formatClock(sec, fps = model.FPS) {
  const rate = Number.isFinite(fps) && fps > 0 ? fps : model.FPS;
  const frames = Math.max(0, Math.round((Number(sec) || 0) * rate));
  const totalSec = Math.floor(frames / rate);
  const mm = pad2(Math.floor(totalSec / 60));
  const ss = pad2(totalSec % 60);
  const ff = pad2(frames % Math.round(rate));
  return `${mm}:${ss}.${ff}`;
}

export function resolveTakeViewUrl(file, viewUrl = null) {
  if (!file) return '';
  if (typeof file === 'string') return file;
  if (typeof viewUrl === 'function') {
    const resolved = viewUrl(file);
    if (resolved) return resolved;
  }
  if (file.download_url) return String(file.download_url);
  if (file.url) return String(file.url);
  if (!file.filename) return '';
  const params = new URLSearchParams({
    filename: file.filename,
    subfolder: file.subfolder ?? '',
    type: file.type ?? 'output',
    ...(file.v != null ? {v: String(file.v)} : {}),
  });
  return `/view?${params.toString()}`;
}

export function describeCandidate(candidate) {
  if (!candidate) return '';
  const {take, isActive} = candidate;
  const prefix = isActive ? 'Active' : 'Saved';
  const origin = take?.imported
    ? (take.source_name ? `Imported (${take.source_name})` : 'Imported')
    : `${whenStamp(take?.created)} · ${seedLabel(take?.seed)}`;
  const rating = Number(take?.rating) > 0 ? ` · ${'★'.repeat(take.rating)}` : '';
  const tag = take?.tag ? ` · ${take.tag}` : '';
  const fit = !isActive && take?.usable === false ? ' · [Unusable]' : '';
  return `${prefix} · ${origin}${rating}${tag}${fit}`;
}

function resolveActiveFallbackVideo(section, kind, boxId, patchId) {
  const editor = section?.panel?.editor;
  if (!editor) return null;
  if (kind === 'bridge') {
    const bst = (boxId && editor.bridgeStatusOf?.(boxId))
      ?? editor.status?.bridges?.find?.((item) => item?.box === boxId)
      ?? null;
    if (!bst || bst.status === 'missing') return null;
    return bst.video?.file ?? (bst.video?.filename ? bst.video : null);
  }
  const box = editor.state?.boxes?.find?.((item) => item?.id === boxId) ?? editor.box?.() ?? null;
  const st = (box && editor.statusOf?.(box))
    ?? editor.status?.boxes?.find?.((item) => item?.id === boxId)
    ?? null;
  if (!st || st.status === 'missing') return null;
  if (kind === 'patch') {
    const pst = st.patches?.find?.((item) => item?.id === patchId) ?? null;
    return pst?.video?.file ?? (pst?.video?.filename ? pst.video : null);
  }
  return st.video?.file ?? (st.video?.filename ? st.video : null);
}

/**
 * Returns all playable take candidates ({ key, isActive, take, video, url, usable, why })
 * for a Clip (`box`), Bridge (`bridge`), or Patch (`patch`) TakesPanel section.
 */
export function resolveSectionCandidates(section, part = null) {
  const panel = section?.panel;
  const editor = panel?.editor;
  const kind = section?.kind ?? (section?.patch ? 'patch' : section?.bridge ? 'bridge' : 'box');
  const boxId = panel?.list?.box ?? panel?.patchTarget?.boxId ?? editor?.box?.()?.id ?? null;
  const patchId = kind === 'patch' ? (panel?.list?.patch ?? panel?.patchTarget?.patchId ?? null) : null;
  const resolvedPart = part ?? (
    kind === 'patch'
      ? panel?.list?.found?.patch
      : kind === 'bridge'
        ? panel?.list?.found?.bridge
        : panel?.list?.found?.box
  );
  if (!resolvedPart || resolvedPart.error) return [];

  const viewUrl = typeof editor?.host?.viewUrl === 'function'
    ? (file) => editor.host.viewUrl(file)
    : null;
  const out = [];

  if (resolvedPart.in_use) {
    const activeVideo = resolvedPart.in_use.video ?? resolveActiveFallbackVideo(section, kind, boxId, patchId);
    const activeUrl = resolveTakeViewUrl(activeVideo, viewUrl);
    if (activeUrl) {
      out.push({
        key: `active:${resolvedPart.in_use.created ?? 'current'}`,
        isActive: true,
        take: resolvedPart.in_use,
        video: activeVideo,
        url: activeUrl,
        usable: true,
        why: '',
      });
    }
  }

  const takes = Array.isArray(resolvedPart.takes) ? resolvedPart.takes : [];
  for (let i = 0; i < takes.length; i += 1) {
    const take = takes[i];
    if (!take) continue;
    const url = resolveTakeViewUrl(take.video, viewUrl);
    if (!url) continue;
    out.push({
      key: take.folder ? `saved:${take.folder}` : `saved:${take.created ?? i}:${i}`,
      isActive: false,
      take,
      video: take.video,
      url,
      usable: take.usable !== false,
      why: take.why ?? '',
    });
  }
  return out;
}

export function canCompareTakes(section, part = null) {
  injectTakeCompareStyle();
  if (!part && !section?.panel?.list?.found) return false;
  if (part?.error) return false;
  return resolveSectionCandidates(section, part).length >= 2;
}

export function pickDefaultPair(candidates, preferredTakeB = null) {
  if (!Array.isArray(candidates) || candidates.length === 0) return {indexA: 0, indexB: 0};
  if (candidates.length === 1) return {indexA: 0, indexB: 0};

  const indexA = 0;
  if (preferredTakeB) {
    const matchIdx = candidates.findIndex((c, idx) => idx !== indexA && (
      c.take === preferredTakeB
      || (preferredTakeB.folder && c.take?.folder === preferredTakeB.folder)
      || (!c.isActive && preferredTakeB.created && c.take?.created === preferredTakeB.created)
    ));
    if (matchIdx >= 0) return {indexA, indexB: matchIdx};
  }

  let bestIdx = -1;
  let bestScore = -Infinity;
  for (let i = 0; i < candidates.length; i += 1) {
    if (i === indexA) continue;
    const c = candidates[i];
    const usableBonus = c.usable ? 1000 : 0;
    const ratingBonus = (Number(c.take?.rating) || 0) * 10;
    const recencyBonus = Math.max(0, 50 - i);
    const score = usableBonus + ratingBonus + recencyBonus;
    if (score > bestScore) {
      bestScore = score;
      bestIdx = i;
    }
  }
  return {indexA, indexB: bestIdx >= 0 ? bestIdx : 1};
}

function extractStatusMedia(entry, {preferStack = true} = {}) {
  if (!entry || typeof entry !== 'object' || entry.status === 'missing') return null;
  const stackFile = entry.stack?.file ?? (entry.stack?.filename ? entry.stack : null);
  const videoFile = entry.video?.file ?? (entry.video?.filename ? entry.video : null);
  if (preferStack && stackFile) {
    return {
      file: stackFile,
      stacked: true,
      fps: Number(entry.stack?.fps || entry.video?.fps) || model.FPS,
      frames: Number(entry.stack?.frames) || 0,
    };
  }
  if (videoFile) {
    return {
      file: videoFile,
      stacked: false,
      fps: Number(entry.video?.fps) || model.FPS,
      frames: Number(entry.video?.frames) || 0,
    };
  }
  if (stackFile) {
    return {
      file: stackFile,
      stacked: true,
      fps: Number(entry.stack?.fps) || model.FPS,
      frames: Number(entry.stack?.frames) || 0,
    };
  }
  return null;
}

/**
 * Resolves the 1.0s preceding-clip continuity lead-in window for Clip takes, Bridge takes, and Patch takes.
 */
export function resolvePrecedingLeadIn(editor, section, {leadInSec = DEFAULT_LEAD_IN_SEC} = {}) {
  const state = editor?.state;
  const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
  const panel = section?.panel;
  const kind = section?.kind ?? (section?.patch ? 'patch' : section?.bridge ? 'bridge' : 'box');
  const boxId = panel?.list?.box ?? panel?.patchTarget?.boxId ?? editor?.box?.()?.id ?? null;
  const boxIndex = boxes.findIndex((b) => b?.id === boxId);
  if (boxIndex < 0) {
    return {available: false, reason: 'Clip not found in Timeline.'};
  }

  const viewUrl = typeof editor?.host?.viewUrl === 'function'
    ? (file) => editor.host.viewUrl(file)
    : null;
  const statusForIndex = (idx) => {
    const b = boxes[idx];
    if (!b) return null;
    const statusBoxes = Array.isArray(editor?.status?.boxes) ? editor.status.boxes : [];
    const positional = statusBoxes[idx];
    return editor?.statusOf?.(b)
      ?? statusBoxes.find((item) => item?.id === b.id)
      ?? (positional && (!positional.id || positional.id === b.id) ? positional : null)
      ?? null;
  };
  const windowSec = Math.max(0.1, Number(leadInSec) || DEFAULT_LEAD_IN_SEC);

  // Mid-clip patch: lead-in comes from the 1.0s of the same clip immediately preceding patch.in_frame.
  if (kind === 'patch') {
    const patchId = panel?.list?.patch ?? panel?.patchTarget?.patchId ?? null;
    const curBox = boxes[boxIndex];
    const patch = curBox?.patches?.find?.((p) => p?.id === patchId) ?? null;
    const patchIn = Number.isInteger(patch?.in_frame) ? patch.in_frame : 0;
    const curTrimIn = Number.isInteger(curBox?.trim_in) && curBox.trim_in > 0 ? curBox.trim_in : 0;
    if (patchIn > curTrimIn) {
      const curMedia = extractStatusMedia(statusForIndex(boxIndex), {preferStack: false});
      const curUrl = curMedia ? resolveTakeViewUrl(curMedia.file, viewUrl) : '';
      if (curMedia && curUrl) {
        const fps = curMedia.fps || model.FPS;
        const endSec = patchIn / fps;
        const startSec = Math.max(curTrimIn / fps, endSec - windowSec);
        const durationSec = Math.max(0, endSec - startSec);
        if (durationSec > 1e-4) {
          return {
            available: true,
            sourceKind: 'same_clip_prefix',
            clipNumber: boxIndex + 1,
            boxId: curBox.id,
            url: curUrl,
            startSec,
            endSec,
            durationSec,
            fps,
            speed: 1,
            reverse: false,
            pitchPreserve: true,
            takeEntryFrame: 0,
            label: `Pre-roll Clip ${boxIndex + 1} (${durationSec.toFixed(1)}s)`,
            reason: '',
          };
        }
      }
    }
  }

  let prevIndex = null;
  if (tracks.enabled(state)) {
    const durationFn = (item, i) => model.visibleFrames(state, i);
    let cursor = boxIndex;
    const visited = new Set([cursor]);
    while (cursor != null) {
      const cand = tracks.previousIndex(state, cursor, false, durationFn);
      if (cand == null || visited.has(cand)) break;
      visited.add(cand);
      if (boxes[cand] && !model.clipDisabled(boxes[cand])) {
        prevIndex = cand;
        break;
      }
      cursor = cand;
    }
    if (prevIndex == null) {
      for (let i = boxIndex - 1; i >= 0; i--) {
        if (boxes[i] && !model.clipDisabled(boxes[i])) {
          prevIndex = i;
          break;
        }
      }
    }
  } else {
    for (let i = boxIndex - 1; i >= 0; i--) {
      if (boxes[i] && !model.clipDisabled(boxes[i])) {
        prevIndex = i;
        break;
      }
    }
  }
  if (prevIndex == null || prevIndex < 0 || !boxes[prevIndex]) {
    return {
      available: false,
      reason: boxIndex === 0 ? 'No preceding clip before Clip 1.' : 'No enabled preceding clip available.',
    };
  }

  const prevBox = boxes[prevIndex];
  const prevMedia = extractStatusMedia(statusForIndex(prevIndex), {preferStack: true});
  const prevUrl = prevMedia ? resolveTakeViewUrl(prevMedia.file, viewUrl) : '';
  if (!prevMedia || !prevUrl) {
    return {
      available: false,
      clipNumber: prevIndex + 1,
      reason: `Clip ${prevIndex + 1} has no rendered video yet.`,
    };
  }

  const fps = prevMedia.fps || model.FPS;
  const rendered = model.renderedFrames(state, prevIndex) || prevMedia.frames || Math.round(windowSec * fps);
  const visible = model.visibleFrames(state, prevIndex) || rendered;
  const trimIn = Number.isInteger(prevBox?.trim_in) && prevBox.trim_in > 0 ? prevBox.trim_in : 0;
  const trimOut = Number.isInteger(prevBox?.trim_out) && prevBox.trim_out > 0
    ? Math.min(rendered, prevBox.trim_out)
    : rendered;
  const stacked = Boolean(prevMedia.stacked);
  const speed = stacked ? 1 : model.clipSpeed(prevBox);
  const reverse = stacked ? false : model.clipReverse(prevBox);
  const pitchPreserve = stacked || prevBox?.freeze ? true : model.clipAudioPitchPreserve(prevBox);

  let startSec;
  let endSec;
  let durationSec;
  if (stacked) {
    const endFrames = prevMedia.frames > 0 ? prevMedia.frames : visible;
    endSec = Math.max(0, endFrames / fps);
    startSec = Math.max(0, endSec - windowSec);
    durationSec = Math.max(0, endSec - startSec);
  } else {
    const minSec = Math.max(0, trimIn / fps);
    const maxSec = Math.max(minSec, trimOut / fps);
    const sourceWindowSec = windowSec * speed;
    if (reverse) {
      startSec = minSec;
      endSec = Math.min(maxSec, minSec + sourceWindowSec);
    } else {
      endSec = maxSec;
      startSec = Math.max(minSec, maxSec - sourceWindowSec);
    }
    durationSec = Math.max(0, (endSec - startSec) / speed);
  }
  if (durationSec <= 1e-4) {
    return {
      available: false,
      clipNumber: prevIndex + 1,
      reason: `Clip ${prevIndex + 1} has zero visible duration.`,
    };
  }

  const curBox = boxes[boxIndex];
  const takeEntryFrame = kind === 'box' && Number.isInteger(curBox?.trim_in) && curBox.trim_in > 0
    ? curBox.trim_in
    : 0;

  return {
    available: true,
    sourceKind: 'preceding_clip',
    clipNumber: prevIndex + 1,
    boxId: prevBox.id,
    url: prevUrl,
    startSec,
    endSec,
    durationSec,
    fps,
    speed,
    reverse,
    pitchPreserve,
    takeEntryFrame,
    label: `Pre-roll Clip ${prevIndex + 1} (${durationSec.toFixed(1)}s)`,
    reason: '',
  };
}

function setMockMediaProp(video, prop, value) {
  let cur = video;
  while (cur) {
    const desc = Object.getOwnPropertyDescriptor(cur, prop);
    if (desc) {
      if (desc.writable === true || typeof desc.set === 'function') {
        video[prop] = value;
      }
      return;
    }
    cur = Object.getPrototypeOf(cur);
  }
  video[prop] = value;
}

function initVideoElement(video) {
  video.playsInline = true;
  video.preload = 'auto';
  video.muted = true;
  if (typeof video.currentTime !== 'number') setMockMediaProp(video, 'currentTime', 0);
  if (typeof video.duration !== 'number') setMockMediaProp(video, 'duration', NaN);
  if (typeof video.paused !== 'boolean') setMockMediaProp(video, 'paused', true);
  if (typeof video.ended !== 'boolean') setMockMediaProp(video, 'ended', false);
  if (typeof video.playbackRate !== 'number') setMockMediaProp(video, 'playbackRate', 1);
  if (typeof video.defaultPlaybackRate !== 'number') setMockMediaProp(video, 'defaultPlaybackRate', 1);
  return video;
}

function playMedia(video) {
  if (!video) return;
  setMockMediaProp(video, 'paused', false);
  setMockMediaProp(video, 'ended', false);
  if (typeof video.play === 'function') {
    try {
      const res = video.play();
      if (res && typeof res.catch === 'function') res.catch(() => {});
    } catch {
      // Ignore autoplay rejections in headless/test environments.
    }
  }
}

function pauseMedia(video) {
  if (!video) return;
  setMockMediaProp(video, 'paused', true);
  if (typeof video.pause === 'function') {
    try { video.pause(); } catch {}
  }
}

function clampToMedia(video, sec) {
  const target = Math.max(0, Number(sec) || 0);
  const dur = video?.duration;
  if (Number.isFinite(dur) && dur > 0) return Math.min(target, dur);
  return target;
}

function seekMedia(video, sec, {tolerance = 0.0005} = {}) {
  if (!video) return;
  const clamped = clampToMedia(video, sec);
  if (!Number.isFinite(video.currentTime) || Math.abs(video.currentTime - clamped) > tolerance) {
    try { video.currentTime = clamped; } catch {}
  }
}

function releaseMedia(video) {
  if (!video) return;
  pauseMedia(video);
  video.removeAttribute?.('src');
  try { video.src = ''; } catch {}
  if (typeof video.load === 'function') {
    try { video.load(); } catch {}
  }
}

const ACTIVE_MODAL_SYMBOL = Symbol.for('h3c.activeTakeCompare');

export function getActiveTakeCompare() {
  return globalThis[ACTIVE_MODAL_SYMBOL] ?? null;
}

export function closeActiveTakeCompare() {
  const cur = globalThis[ACTIVE_MODAL_SYMBOL] ?? null;
  globalThis[ACTIVE_MODAL_SYMBOL] = null;
  if (cur) cur.close({restoreFocus: false});
}

export class TakeCompareModal {
  constructor(section, options = {}) {
    injectTakeCompareStyle();
    this.section = section;
    this.panel = section?.panel ?? null;
    this.editor = this.panel?.editor ?? options.editor ?? null;
    this.kind = section?.kind ?? (section?.patch ? 'patch' : section?.bridge ? 'bridge' : 'box');
    this.boxId = this.panel?.list?.box ?? this.panel?.patchTarget?.boxId ?? this.editor?.box?.()?.id ?? null;
    this.patchId = this.kind === 'patch'
      ? (this.panel?.list?.patch ?? this.panel?.patchTarget?.patchId ?? null)
      : null;
    this.opener = options.opener ?? (typeof document !== 'undefined' ? document.activeElement : null);
    this.mount = options.mount ?? null;
    this.leadInWindowSec = options.leadInSec ?? DEFAULT_LEAD_IN_SEC;

    this.candidates = resolveSectionCandidates(section, options.part ?? null);
    const {indexA, indexB} = pickDefaultPair(this.candidates, options.takeB ?? null);
    this.indexA = indexA;
    this.indexB = indexB;

    this.mode = COMPARE_MODES.includes(options.mode) ? options.mode : 'side';
    this.wipePercent = Number.isFinite(options.wipePercent) ? clamp(options.wipePercent, 0, 100) : 50;
    this.flipSide = 'a';
    this.audioMode = AUDIO_MODES.includes(options.audioMode) ? options.audioMode : 'a';
    this.loop = options.loop !== undefined ? Boolean(options.loop) : true;
    this.leadIn = resolvePrecedingLeadIn(this.editor, section, {leadInSec: this.leadInWindowSec});
    this.leadInEnabled = Boolean(options.leadIn && this.leadIn.available);

    this.playing = false;
    this.inLeadInPhase = this.leadInActive();
    this.cursorSec = 0;
    this.inFrame = null;
    this.outFrame = null;
    this._hasCustomModalRange = false;
    this.confirmWarnings = null;
    this.bannerMessage = '';
    this.bannerKind = ''; // '' | 'warn' | 'error'
    this.usingInFlight = false;
    this._closed = false;
    this._rafId = null;
    this._leadReverseStepper = null;
    this._draggingWipe = null;

    this._initInheritedRange();
    this._build();
    this._loadSelectedSources();
    this.seek(0);
    this._syncUI();
  }

  get isOpen() {
    return Boolean(!this._closed && this.dialog?.open);
  }

  get takeA() {
    return this.candidates[this.indexA] ?? null;
  }

  get takeB() {
    return this.candidates[this.indexB] ?? null;
  }

  get boxIndex() {
    const boxes = this.editor?.state?.boxes;
    if (!Array.isArray(boxes)) return -1;
    return boxes.findIndex((b) => b?.id === this.boxId);
  }

  get fps() {
    const rate = Number(this.takeA?.take?.generation?.fps || this.takeB?.take?.generation?.fps || model.FPS);
    return Number.isFinite(rate) && rate > 0 ? rate : model.FPS;
  }

  leadInActive() {
    return Boolean(this.leadInEnabled && this.leadIn?.available);
  }

  seamSec() {
    return this.leadInActive() ? this.leadIn.durationSec : 0;
  }

  takeEntrySec() {
    if (!this.leadInActive()) return 0;
    return Math.max(0, (Number(this.leadIn.takeEntryFrame) || 0) / this.fps);
  }

  rawTakeDurationSec() {
    const fps = this.fps;
    const framesA = Number(this.takeA?.take?.generation?.frames) || 0;
    const framesB = Number(this.takeB?.take?.generation?.frames) || 0;
    const durA = Number.isFinite(this.videoA?.duration) && this.videoA.duration > 0
      ? this.videoA.duration
      : (framesA > 0 ? framesA / fps : 0);
    const durB = Number.isFinite(this.videoB?.duration) && this.videoB.duration > 0
      ? this.videoB.duration
      : (framesB > 0 ? framesB / fps : 0);
    const known = Math.max(durA, durB);
    if (known > 0) return known;

    const state = this.editor?.state;
    const bIdx = this.boxIndex;
    if (this.kind === 'box' && bIdx >= 0) {
      const rendered = model.renderedFrames(state, bIdx);
      if (rendered > 0) return rendered / fps;
    } else if (this.kind === 'bridge') {
      const br = state?.bridges?.find?.((item) => item?.before === this.boxId);
      if (Number(br?.frames) > 0) return Number(br.frames) / fps;
    } else if (this.kind === 'patch' && bIdx >= 0) {
      const patch = state?.boxes?.[bIdx]?.patches?.find?.((p) => p?.id === this.patchId);
      const span = (Number(patch?.out_frame) || 0) - (Number(patch?.in_frame) || 0);
      if (span > 0) return span / fps;
    }
    return 97 / fps;
  }

  takePlayDurationSec() {
    return Math.max(1 / this.fps, this.rawTakeDurationSec() - this.takeEntrySec());
  }

  totalDurationSec() {
    return this.seamSec() + this.takePlayDurationSec();
  }

  totalTakeFrames() {
    const state = this.editor?.state;
    const bIdx = this.boxIndex;
    if (this.kind === 'box' && bIdx >= 0) {
      const rendered = model.renderedFrames(state, bIdx);
      if (rendered > 0) return rendered;
    }
    return Math.max(1, Math.round(this.rawTakeDurationSec() * this.fps));
  }

  currentTakeFrame() {
    const seam = this.seamSec();
    const entryFrame = Math.round(this.takeEntrySec() * this.fps);
    if (this.cursorSec < seam) return entryFrame;
    const offsetFrames = Math.round((this.cursorSec - seam) * this.fps);
    return clamp(entryFrame + offsetFrames, 0, this.totalTakeFrames());
  }

  _initInheritedRange() {
    if (this.kind !== 'box') return;
    const bIdx = this.boxIndex;
    if (bIdx < 0) return;
    const range = this.editor?.activeRange?.();
    if (!range) return;
    const cls = this.editor?.classifyActiveRange?.(range);
    if (cls?.kind === 'clip' && cls.boxIndex === bIdx && cls.localOut > cls.localIn) {
      this.inFrame = cls.localIn;
      this.outFrame = cls.localOut;
    }
  }

  _defaultCompBounds() {
    const total = this.totalTakeFrames();
    const box = this.editor?.state?.boxes?.[this.boxIndex];
    const tIn = Number.isInteger(box?.trim_in) && box.trim_in > 0 ? Math.min(box.trim_in, total - 1) : 0;
    const tOut = Number.isInteger(box?.trim_out) && box.trim_out > tIn ? Math.min(total, box.trim_out) : total;
    return {defaultIn: tIn, defaultOut: Math.max(tIn + 1, tOut), total};
  }

  effectiveCompRange() {
    if (this.kind !== 'box') return null;
    const {defaultIn, defaultOut, total} = this._defaultCompBounds();
    const hasIn = Number.isInteger(this.inFrame);
    const hasOut = Number.isInteger(this.outFrame);
    if (!hasIn && !hasOut) {
      return {inFrame: defaultIn, outFrame: defaultOut, isSubRange: false};
    }
    const lo = hasIn ? clamp(this.inFrame, 0, Math.max(0, total - 1)) : defaultIn;
    const hi = hasOut ? clamp(this.outFrame, lo + 1, total) : Math.max(lo + 1, defaultOut);
    if (hi <= lo) return {inFrame: defaultIn, outFrame: defaultOut, isSubRange: false};
    return {inFrame: lo, outFrame: hi, isSubRange: true};
  }

  _headerTitle() {
    const num = this.boxIndex >= 0 ? this.boxIndex + 1 : (Number(this.editor?.selected) || 0) + 1;
    if (this.kind === 'patch') return `Compare Patch Takes · Clip ${num}`;
    if (this.kind === 'bridge') return `Compare Bridge Takes · before Clip ${num}`;
    return `Compare Clip ${num} Takes`;
  }

  _busyOffReason() {
    const editor = this.editor;
    if (!editor) return '';
    const statusError = !editor.stale
      ? (editor.status?.ok === false ? editor.status.error : editor.status?.unavailable || '')
      : '';
    if (editor.status?.ok !== true) {
      return statusError || 'Wait for the Timeline’s status to catch up with the last edit.';
    }
    if (statusError) return statusError;
    if (this.panel?.list?.found?.busy) return 'Wait until this sequence’s runs finish.';
    return '';
  }

  _build() {
    const dialog = this.dialog = el('dialog', 'h3c-dialog h3ctcmp-dialog');
    dialog.setAttribute('data-h3c-surface', '');
    this._focusManager = createModalFocusManager({
      container: () => this.dialog,
      initialFocus: () => this.playBtn,
      restoreFocus: false,
    });
    dialog.setAttribute('aria-label', this._headerTitle());

    // 1. Header
    const head = el('div', 'h3ctcmp-head');
    const titleWrap = el('div', 'h3ctcmp-title-wrap');
    this.titleEl = el('strong', 'h3ctcmp-title', this._headerTitle());
    this.phasePill = el('span', 'h3ctcmp-phase-pill', '');
    titleWrap.append(this.titleEl, this.phasePill);

    const modesWrap = el('div', 'h3ctcmp-modes');
    modesWrap.setAttribute('role', 'group');
    modesWrap.setAttribute('aria-label', 'Visual compare mode');
    this.modeButtons = new Map();
    for (const [modeId, label, tip] of [
      ['side', 'Side-by-Side', 'Side-by-Side 2-up view (1)'],
      ['wipe', 'Split-Wipe', 'Interactive vertical Split-Wipe curtain (2)'],
      ['flip', 'Rapid Flip', 'Full-frame Rapid A/B Flip — press F to toggle A/B (3)'],
    ]) {
      const btn = el('button', 'h3ctcmp-btn', label);
      btn.type = 'button';
      btn.title = tip;
      btn.dataset.mode = modeId;
      btn.addEventListener('click', () => this.setMode(modeId));
      this.modeButtons.set(modeId, btn);
      modesWrap.append(btn);
    }

    this.leadInBtn = withIcon(
      el('button', 'h3ctcmp-btn h3ctcmp-btn-leadin', this.leadIn.available ? this.leadIn.label : 'Pre-roll Clip N−1 (1.0s)'),
      'rewind',
      this.leadIn.available ? this.leadIn.label : 'Pre-roll Clip N−1 (1.0s)',
      {text: true},
    );
    this.leadInBtn.type = 'button';
    this.leadInBtn.addEventListener('click', () => this.toggleLeadIn());

    this.closeBtn = withIcon(el('button', 'h3ctcmp-btn h3ctcmp-close', '×'), 'close', 'Close');
    this.closeBtn.type = 'button';
    this.closeBtn.title = 'Close compare player (Esc)';
    this.closeBtn.addEventListener('click', () => this.close());

    head.append(titleWrap, modesWrap, this.leadInBtn, this.closeBtn);

    // 2. Take A / Swap / Take B selector & rating strip
    const selectors = el('div', 'h3ctcmp-selectors');
    const slotA = this._buildSlotCard('a');
    this.swapBtn = withIcon(
      el('button', 'h3ctcmp-btn h3ctcmp-swap', 'Swap A ↔ B'),
      'shuffle',
      'Swap A ↔ B',
      {text: true},
    );
    this.swapBtn.type = 'button';
    this.swapBtn.title = 'Swap Take A and Take B instantaneously (S)';
    this.swapBtn.addEventListener('click', () => this.swapAB());
    const slotB = this._buildSlotCard('b');
    selectors.append(slotA, this.swapBtn, slotB);

    // 3. Inline confirmation / feedback banner
    this.bannerEl = el('div', 'h3ctcmp-banner');
    this.bannerEl.hidden = true;
    this.bannerTextEl = el('span', 'h3ctcmp-banner-text');
    this.bannerActionsEl = el('div', 'h3ctcmp-banner-actions');
    this.confirmYesBtn = el('button', 'h3ctcmp-btn h3ctcmp-btn-primary', 'Use Take B anyway');
    this.confirmYesBtn.type = 'button';
    this.confirmYesBtn.addEventListener('click', () => this.confirmUseTakeB());
    this.confirmNoBtn = el('button', 'h3ctcmp-btn', 'Cancel');
    this.confirmNoBtn.type = 'button';
    this.confirmNoBtn.addEventListener('click', () => this.cancelConfirmUse());
    this.bannerActionsEl.append(this.confirmYesBtn, this.confirmNoBtn);
    this.bannerEl.append(this.bannerTextEl, this.bannerActionsEl);

    // 4. Dual-<video> + Lead-In Stage
    const stage = el('div', 'h3ctcmp-stage');
    const viewport = this.viewport = el('div', 'h3ctcmp-viewport');
    viewport.dataset.mode = this.mode;

    this.paneA = el('div', 'h3ctcmp-pane h3ctcmp-pane-a');
    this.videoA = initVideoElement(el('video', 'h3ctcmp-video h3ctcmp-video-a'));
    this.leadWrapA = el('div', 'h3ctcmp-lead-wrap h3ctcmp-lead-wrap-a');
    this.leadWrapA.hidden = true;
    this.leadVideoA = initVideoElement(el('video', 'h3ctcmp-lead-video h3ctcmp-lead-video-a'));
    this.leadTagA = el('span', 'h3ctcmp-lead-tag');
    this.leadWrapA.append(this.leadVideoA, this.leadTagA);
    this.cornerA = el('span', 'h3ctcmp-corner h3ctcmp-corner-a');
    this.paneA.append(this.videoA, this.leadWrapA, this.cornerA);

    this.paneB = el('div', 'h3ctcmp-pane h3ctcmp-pane-b');
    this.videoB = initVideoElement(el('video', 'h3ctcmp-video h3ctcmp-video-b'));
    this.leadWrapB = el('div', 'h3ctcmp-lead-wrap h3ctcmp-lead-wrap-b');
    this.leadWrapB.hidden = true;
    this.leadVideoB = initVideoElement(el('video', 'h3ctcmp-lead-video h3ctcmp-lead-video-b'));
    this.leadTagB = el('span', 'h3ctcmp-lead-tag');
    this.leadWrapB.append(this.leadVideoB, this.leadTagB);
    this.cornerB = el('span', 'h3ctcmp-corner h3ctcmp-corner-b');
    this.paneB.append(this.videoB, this.leadWrapB, this.cornerB);

    // Split-wipe curtain + handle
    this.curtainEl = el('div', 'h3ctcmp-curtain');
    this.curtainHandle = el('div', 'h3ctcmp-curtain-handle', '⇔');
    this.curtainHandle.tabIndex = 0;
    this.curtainHandle.setAttribute('role', 'slider');
    this.curtainHandle.setAttribute('aria-label', 'Split-wipe curtain');
    this.curtainHandle.setAttribute('aria-valuemin', '0');
    this.curtainHandle.setAttribute('aria-valuemax', '100');
    this.curtainHandle.addEventListener('keydown', (event) => {
      const step = event.shiftKey ? 10 : 2;
      if (event.key === 'ArrowLeft') {
        event.preventDefault();
        event.stopPropagation();
        this.setWipe(this.wipePercent - step);
      } else if (event.key === 'ArrowRight') {
        event.preventDefault();
        event.stopPropagation();
        this.setWipe(this.wipePercent + step);
      } else if (event.key === 'Home') {
        event.preventDefault();
        event.stopPropagation();
        this.setWipe(0);
      } else if (event.key === 'End') {
        event.preventDefault();
        event.stopPropagation();
        this.setWipe(100);
      }
    });
    this.curtainEl.append(this.curtainHandle);

    // Mode-specific floating overlay bar (wipe slider OR rapid flip toggle button)
    this.overlayBar = el('div', 'h3ctcmp-stage-overlay-bar');
    this.wipeRangeLabel = el('span', 'h3ctcmp-wipe-label', 'Wipe 50%');
    this.wipeRange = el('input', 'h3ctcmp-wipe-range');
    this.wipeRange.type = 'range';
    this.wipeRange.min = '0';
    this.wipeRange.max = '100';
    this.wipeRange.step = '0.5';
    this.wipeRange.value = String(this.wipePercent);
    this.wipeRange.setAttribute('aria-label', 'Split-wipe position');
    this.wipeRange.addEventListener('input', () => this.setWipe(Number(this.wipeRange.value)));

    this.flipToggleBtn = el('button', 'h3ctcmp-btn h3ctcmp-flip-btn', 'Flip A ↔ B (F)');
    this.flipToggleBtn.type = 'button';
    this.flipToggleBtn.title = 'Rapidly flip between Take A and Take B (F)';
    this.flipToggleBtn.addEventListener('click', () => this.flipAB());
    this.overlayBar.append(this.wipeRangeLabel, this.wipeRange, this.flipToggleBtn);

    viewport.append(this.paneA, this.paneB, this.curtainEl);
    stage.append(viewport, this.overlayBar);

    this._bindStagePointerEvents();
    this._bindMediaEvents();

    // 5. Frame-locked Transport, Audio Solo, Range & Editorial Decisions Footer
    const footer = el('div', 'h3ctcmp-footer');
    const scrubRow = el('div', 'h3ctcmp-scrub-row');
    this.rangeFillEl = el('div', 'h3ctcmp-range-fill');
    this.rangeFillEl.hidden = true;
    this.cutTickEl = el('div', 'h3ctcmp-cut-tick');
    this.cutTickEl.hidden = true;
    this.cutTickEl.append(el('span', 'h3ctcmp-cut-label', 'CUT'));
    this.scrubber = el('input', 'h3ctcmp-scrubber');
    this.scrubber.type = 'range';
    this.scrubber.min = '0';
    this.scrubber.max = '1';
    this.scrubber.step = '0.001';
    this.scrubber.value = '0';
    this.scrubber.setAttribute('aria-label', 'Compare timeline scrubber');
    this.scrubber.addEventListener('input', () => {
      const nextSec = Number(this.scrubber.value);
      this.pause();
      this.seek(nextSec);
    });
    scrubRow.append(this.rangeFillEl, this.cutTickEl, this.scrubber);

    const controls = el('div', 'h3ctcmp-controls');

    // Transport group
    const transportGroup = el('div', 'h3ctcmp-group h3ctcmp-transport');
    this.stepBackBtn = withIcon(el('button', 'h3ctcmp-btn', '-1f'), 'stepBack', 'Step back 1 frame (,)', {text: false});
    this.stepBackBtn.type = 'button';
    this.stepBackBtn.title = 'Step back 1 frame (,)';
    this.stepBackBtn.addEventListener('click', () => this.stepFrames(-1));

    this.playBtn = withIcon(el('button', 'h3ctcmp-btn h3ctcmp-play', 'Play'), 'play', 'Play', {text: true});
    this.playBtn.type = 'button';
    this.playBtn.title = 'Play / Pause synchronized takes (Space)';
    this.playBtn.addEventListener('click', () => this.togglePlay());

    this.stepFwdBtn = withIcon(el('button', 'h3ctcmp-btn', '+1f'), 'stepFwd', 'Step forward 1 frame (.)', {text: false});
    this.stepFwdBtn.type = 'button';
    this.stepFwdBtn.title = 'Step forward 1 frame (.)';
    this.stepFwdBtn.addEventListener('click', () => this.stepFrames(1));

    this.loopBtn = withIcon(el('button', 'h3ctcmp-btn', 'Loop'), 'loop', 'Loop', {text: true});
    this.loopBtn.type = 'button';
    this.loopBtn.title = 'Loop playback (L)';
    this.loopBtn.addEventListener('click', () => this.toggleLoop());

    this.timecodeEl = el('output', 'h3ctcmp-timecode', '00:00.00 · f0');
    this.timecodeEl.setAttribute('aria-label', 'Synchronized timecode and frame');
    transportGroup.append(this.stepBackBtn, this.playBtn, this.stepFwdBtn, this.loopBtn, this.timecodeEl);

    // Audio Solo A / Solo B / Mute group
    const audioGroup = el('div', 'h3ctcmp-group h3ctcmp-audio');
    audioGroup.setAttribute('role', 'group');
    audioGroup.setAttribute('aria-label', 'Audio solo and mute');
    this.audioButtons = new Map();
    for (const [aMode, label, tip] of [
      ['a', 'Solo A', 'Listen to Take A audio'],
      ['b', 'Solo B', 'Listen to Take B audio'],
      ['mute', 'Mute', 'Mute compare audio (M)'],
    ]) {
      const btn = el('button', 'h3ctcmp-btn', label);
      btn.type = 'button';
      btn.title = tip;
      btn.dataset.audio = aMode;
      btn.addEventListener('click', () => this.setAudioMode(aMode));
      this.audioButtons.set(aMode, btn);
      audioGroup.append(btn);
    }

    // [In, Out] Range group for Comping
    const rangeGroup = this.rangeGroup = el('div', 'h3ctcmp-group h3ctcmp-range');
    this.markInBtn = withIcon(el('button', 'h3ctcmp-btn', 'In'), 'markIn', 'Mark In', {text: true});
    this.markInBtn.type = 'button';
    this.markInBtn.title = 'Mark Comp In at current frame (I)';
    this.markInBtn.addEventListener('click', () => this.markIn());

    this.markOutBtn = withIcon(el('button', 'h3ctcmp-btn', 'Out'), 'markOut', 'Mark Out', {text: true});
    this.markOutBtn.type = 'button';
    this.markOutBtn.title = 'Mark Comp Out at current frame (O)';
    this.markOutBtn.addEventListener('click', () => this.markOut());

    this.rangePillEl = el('span', 'h3ctcmp-range-pill');
    this.rangePillText = el('span', 'h3ctcmp-range-pill-text');
    this.clearRangeBtn = el('button', 'h3ctcmp-range-clear', '×');
    this.clearRangeBtn.type = 'button';
    this.clearRangeBtn.title = 'Clear marked [In, Out] range (Alt+X)';
    this.clearRangeBtn.setAttribute('aria-label', 'Clear In/Out range');
    this.clearRangeBtn.addEventListener('click', () => this.clearRange());
    this.rangePillEl.append(this.rangePillText, this.clearRangeBtn);
    rangeGroup.append(this.markInBtn, this.markOutBtn, this.rangePillEl);

    // Editorial Decision Actions: Send Range [In, Out] to Comp & Use Take B
    const decisionsGroup = el('div', 'h3ctcmp-group h3ctcmp-decisions');
    this.compBtn = withIcon(
      el('button', 'h3ctcmp-btn h3ctcmp-send-comp', 'Send [In, Out] to Comp'),
      'layers',
      'Send [In, Out] to Comp',
      {text: true},
    );
    this.compBtn.type = 'button';
    this.compBtn.addEventListener('click', () => this.sendRangeToComp());

    this.useBBtn = withIcon(
      el('button', 'h3ctcmp-btn h3ctcmp-btn-primary h3ctcmp-use-b', 'Use Take B'),
      'check',
      'Use Take B',
      {text: true},
    );
    this.useBBtn.type = 'button';
    this.useBBtn.addEventListener('click', () => this.useTakeB());
    decisionsGroup.append(this.compBtn, this.useBBtn);

    controls.append(transportGroup, audioGroup, rangeGroup, decisionsGroup);
    footer.append(scrubRow, controls);

    dialog.append(head, selectors, this.bannerEl, stage, footer);

    dialog.addEventListener('click', (event) => {
      if (event.target === dialog) this.close();
    });
    dialog.addEventListener('keydown', (event) => this._onKeydown(event));
    dialog.addEventListener('cancel', (event) => {
      event.preventDefault?.();
      event.stopPropagation?.();
      if (this.confirmWarnings) this.cancelConfirmUse();
      else this.close();
    });
    dialog.addEventListener('close', () => {
      if (!this._closed) this.close({fromDialogEvent: true});
    });

    this._docKeyHandler = (event) => {
      if (!this.isOpen) return;
      if (this.dialog.contains?.(event.target)) return;
      this._onKeydown(event, {fromDocument: true});
    };
  }

  _buildSlotCard(slot) {
    const isA = slot === 'a';
    const card = el('div', `h3ctcmp-slot h3ctcmp-slot-${slot}`);
    const badge = el('span', `h3ctcmp-badge h3ctcmp-badge-${slot}`, isA ? 'A' : 'B');
    const select = el('select', `h3ctcmp-select h3ctcmp-select-${slot}`);
    select.setAttribute('aria-label', isA ? 'Take A' : 'Take B');
    select.addEventListener('change', () => {
      const idx = Number(select.value);
      if (isA) this.setTakeA(idx);
      else this.setTakeB(idx);
    });
    const meta = el('span', `h3ctcmp-slot-meta h3ctcmp-meta-${slot}`);
    const starsWrap = el('span', `h3ctcmp-stars h3ctcmp-stars-${slot}`);
    starsWrap.setAttribute('role', 'group');
    starsWrap.setAttribute('aria-label', isA ? 'Take A rating' : 'Take B rating');
    const starBtns = [];
    for (let n = 1; n <= 5; n += 1) {
      const star = el('button', 'h3ctcmp-star', '☆');
      star.type = 'button';
      star.dataset.star = String(n);
      star.addEventListener('click', (event) => {
        event.preventDefault();
        this.rateTake(slot, n);
      });
      starBtns.push(star);
      starsWrap.append(star);
    }
    if (isA) {
      this.selectA = select;
      this.metaA = meta;
      this.starsWrapA = starsWrap;
      this.starBtnsA = starBtns;
    } else {
      this.selectB = select;
      this.metaB = meta;
      this.starsWrapB = starsWrap;
      this.starBtnsB = starBtns;
    }
    card.append(badge, select, meta, starsWrap);
    return card;
  }

  _bindStagePointerEvents() {
    const updateFromPointer = (event) => {
      if (this.mode !== 'wipe') return;
      const rect = this.viewport.getBoundingClientRect?.() ?? {
        left: 0,
        width: Number(this.viewport.dataset?.mockWidth) || 1000,
      };
      if (!(rect.width > 0) || !Number.isFinite(event.clientX)) return;
      const pct = ((event.clientX - rect.left) / rect.width) * 100;
      this.setWipe(pct);
    };

    this.viewport.addEventListener('pointerdown', (event) => {
      if (this.mode === 'wipe') {
        if (event.button != null && event.button !== 0) return;
        this._draggingWipe = event.pointerId ?? 'mouse';
        this.viewport.setPointerCapture?.(event.pointerId);
        updateFromPointer(event);
      } else if (this.mode === 'flip') {
        if (event.button != null && event.button !== 0) return;
        this.flipAB();
      }
    });
    this.viewport.addEventListener('pointermove', (event) => {
      if (this._draggingWipe == null) return;
      if (event.pointerId != null && this._draggingWipe !== 'mouse' && event.pointerId !== this._draggingWipe) return;
      updateFromPointer(event);
    });
    const endDrag = (event) => {
      if (this._draggingWipe == null) return;
      if (event?.pointerId != null && this._draggingWipe !== 'mouse' && event.pointerId !== this._draggingWipe) return;
      this._draggingWipe = null;
    };
    this.viewport.addEventListener('pointerup', endDrag);
    this.viewport.addEventListener('pointercancel', endDrag);
  }

  _bindMediaEvents() {
    const onTakeMeta = (video) => () => {
      if (this._closed) return;
      const seam = this.seamSec();
      const takeSec = this.takeEntrySec() + (this.inLeadInPhase ? 0 : Math.max(0, this.cursorSec - seam));
      seekMedia(video, takeSec);
      this._applyAudioMuteState();
      if (this.playing && !this.inLeadInPhase) playMedia(video);
      this._syncUI();
    };
    const onLeadMeta = (video) => () => {
      if (this._closed) return;
      if (this.leadInActive() && this.inLeadInPhase) {
        const leadTime = this._leadTimeForCursor(this.cursorSec);
        seekMedia(video, leadTime);
        this._applyAudioMuteState();
        this._applyLeadInPlaybackRate();
        if (this.playing) {
          if (this._leadInReverse()) {
            if (video === this.leadVideoA) this._startLeadInPlayback();
          } else if (video === this.leadVideoA || this.mode === 'side') {
            playMedia(video);
          }
        }
      }
      this._syncUI();
    };
    this.videoA.addEventListener('loadedmetadata', onTakeMeta(this.videoA));
    this.videoB.addEventListener('loadedmetadata', onTakeMeta(this.videoB));
    this.leadVideoA.addEventListener('loadedmetadata', onLeadMeta(this.leadVideoA));
    this.leadVideoB.addEventListener('loadedmetadata', onLeadMeta(this.leadVideoB));
    this.leadVideoA.addEventListener('timeupdate', () => {
      if (this.playing && this.inLeadInPhase) this.syncFromMedia();
    });
    this.leadVideoA.addEventListener('ended', () => {
      if (this.playing && this.inLeadInPhase) this._enterTakePhaseFromLeadIn();
    });
    this.videoA.addEventListener('timeupdate', () => {
      if (this.playing && !this.inLeadInPhase) this.syncFromMedia();
    });
    this.videoB.addEventListener('timeupdate', () => {
      if (this.playing && !this.inLeadInPhase && this.videoA.ended) this.syncFromMedia();
    });
    const onTakeEnded = () => {
      if (!this.playing || this.inLeadInPhase) return;
      const durA = Number.isFinite(this.videoA.duration) && this.videoA.duration > 0;
      const durB = Number.isFinite(this.videoB.duration) && this.videoB.duration > 0;
      const bothDone = (this.videoA.ended || !durA) && (this.videoB.ended || !durB || Math.abs(this.videoA.duration - this.videoB.duration) < 0.05);
      if (bothDone) this._handlePlaybackReachedEnd();
    };
    this.videoA.addEventListener('ended', onTakeEnded);
    this.videoB.addEventListener('ended', onTakeEnded);
  }

  _loadSelectedSources() {
    const urlA = this.takeA?.url ?? '';
    const urlB = this.takeB?.url ?? '';
    if (this.videoA.getAttribute('src') !== urlA) {
      this.videoA.setAttribute('src', urlA);
      this.videoA.src = urlA;
    }
    if (this.videoB.getAttribute('src') !== urlB) {
      this.videoB.setAttribute('src', urlB);
      this.videoB.src = urlB;
    }
    const leadUrl = this.leadIn.available ? this.leadIn.url : '';
    for (const lv of [this.leadVideoA, this.leadVideoB]) {
      if (leadUrl) {
        if (lv.getAttribute('src') !== leadUrl) {
          lv.setAttribute('src', leadUrl);
          lv.src = leadUrl;
        }
      } else if (lv.getAttribute('src')) {
        releaseMedia(lv);
      }
    }
    this._applyAudioMuteState();
  }

  open() {
    closeActiveTakeCompare();
    globalThis[ACTIVE_MODAL_SYMBOL] = this;
    const host = (typeof document !== 'undefined' && document.body)
      ?? this.mount
      ?? this.section?.root?.parentNode
      ?? this.section?.root
      ?? (typeof document !== 'undefined' ? document.head : null);
    host?.append(this.dialog);
    if (typeof document !== 'undefined') {
      document.addEventListener?.('keydown', this._docKeyHandler, true);
    }
    if (typeof this.dialog.showModal === 'function') {
      try { this.dialog.showModal(); } catch { this.dialog.open = true; }
    } else {
      this.dialog.open = true;
    }
    this._focusManager?.activate({focus: false});
    this.playBtn.focus?.({preventScroll: true});
    return this;
  }

  close({restoreFocus = true, fromDialogEvent = false} = {}) {
    if (this._closed) return;
    this._closed = true;
    this._focusManager?.deactivate({restoreFocus: false});
    this._stopRaf();
    this._stopLeadInPlayback();
    this.playing = false;
    if (typeof document !== 'undefined') {
      document.removeEventListener?.('keydown', this._docKeyHandler, true);
    }
    this._releaseVideoSources();
    if (!fromDialogEvent) {
      try {
        if (typeof this.dialog.close === 'function' && this.dialog.open) this.dialog.close();
        else this.dialog.open = false;
      } catch {
        this.dialog.open = false;
      }
    } else {
      this.dialog.open = false;
    }
    this.dialog.remove?.();
    if (globalThis[ACTIVE_MODAL_SYMBOL] === this) globalThis[ACTIVE_MODAL_SYMBOL] = null;
    if (restoreFocus && this.opener && this.opener.isConnected !== false) {
      this.opener.focus?.({preventScroll: true});
    }
  }

  _releaseVideoSources() {
    for (const v of [this.videoA, this.videoB, this.leadVideoA, this.leadVideoB]) {
      releaseMedia(v);
    }
  }

  _startRaf() {
    this._stopRaf();
    if (typeof globalThis.requestAnimationFrame !== 'function') return;
    const loop = () => {
      if (!this.playing || this._closed) return;
      this.syncFromMedia();
      this._rafId = globalThis.requestAnimationFrame(loop);
    };
    this._rafId = globalThis.requestAnimationFrame(loop);
  }

  _stopRaf() {
    if (this._rafId != null && typeof globalThis.cancelAnimationFrame === 'function') {
      globalThis.cancelAnimationFrame(this._rafId);
    }
    this._rafId = null;
  }

  _resolveCandidateIndex(keyOrIndex) {
    if (typeof keyOrIndex === 'number' && Number.isInteger(keyOrIndex)) {
      return keyOrIndex >= 0 && keyOrIndex < this.candidates.length ? keyOrIndex : -1;
    }
    return this.candidates.findIndex((c) => c.key === keyOrIndex || c.take?.folder === keyOrIndex || c.take?.created === keyOrIndex);
  }

  setTakeA(keyOrIndex) {
    const idx = this._resolveCandidateIndex(keyOrIndex);
    if (idx < 0 || idx === this.indexA) return;
    if (idx === this.indexB && this.candidates.length >= 2) {
      this.indexB = this.indexA;
    }
    this.indexA = idx;
    this.confirmWarnings = null;
    const wasPlaying = this.playing;
    const at = this.cursorSec;
    this._loadSelectedSources();
    this.seek(at, {keepPlaying: wasPlaying});
    this._syncUI();
  }

  setTakeB(keyOrIndex) {
    const idx = this._resolveCandidateIndex(keyOrIndex);
    if (idx < 0 || idx === this.indexB) return;
    if (idx === this.indexA && this.candidates.length >= 2) {
      this.indexA = this.indexB;
    }
    this.indexB = idx;
    this.confirmWarnings = null;
    const wasPlaying = this.playing;
    const at = this.cursorSec;
    this._loadSelectedSources();
    this.seek(at, {keepPlaying: wasPlaying});
    this._syncUI();
  }

  swapAB() {
    if (this.candidates.length < 2) return;
    const prevA = this.indexA;
    this.indexA = this.indexB;
    this.indexB = prevA;
    this.confirmWarnings = null;
    const wasPlaying = this.playing;
    const at = this.cursorSec;
    this._loadSelectedSources();
    this.seek(at, {keepPlaying: wasPlaying});
    this._syncUI();
  }

  setMode(mode) {
    if (!COMPARE_MODES.includes(mode)) return;
    this.mode = mode;
    if (this.playing && this.inLeadInPhase) {
      if (mode === 'side') {
        seekMedia(this.leadVideoB, this.leadVideoA.currentTime);
        if (!this._leadInReverse()) {
          this._applyLeadInPlaybackRate();
          playMedia(this.leadVideoB);
        }
      } else {
        pauseMedia(this.leadVideoB);
      }
    }
    this._syncUI();
  }

  setWipe(percent) {
    if (!Number.isFinite(percent)) return;
    this.wipePercent = clamp(percent, 0, 100);
    this._syncUI();
  }

  flipAB() {
    if (this.mode !== 'flip') {
      this.mode = 'flip';
      this.flipSide = 'b';
    } else {
      this.flipSide = this.flipSide === 'a' ? 'b' : 'a';
    }
    this._syncUI();
  }

  setLeadIn(enabled) {
    const next = Boolean(enabled && this.leadIn.available);
    if (next === this.leadInEnabled) return;
    const wasPlaying = this.playing;
    this.pause();
    this.leadInEnabled = next;
    this.seek(0, {keepPlaying: wasPlaying});
    this._syncUI();
  }

  toggleLeadIn() {
    if (!this.leadIn.available) return;
    this.setLeadIn(!this.leadInEnabled);
  }

  setAudioMode(mode) {
    if (!AUDIO_MODES.includes(mode)) return;
    this.audioMode = mode;
    this._applyAudioMuteState();
    this._syncUI();
  }

  _applyAudioMuteState() {
    if (this.audioMode === 'mute') {
      this.videoA.muted = true;
      this.videoB.muted = true;
      this.leadVideoA.muted = true;
      this.leadVideoB.muted = true;
      return;
    }
    if (this.inLeadInPhase) {
      this.leadVideoA.muted = false;
      this.leadVideoB.muted = true;
      this.videoA.muted = true;
      this.videoB.muted = true;
    } else {
      this.leadVideoA.muted = true;
      this.leadVideoB.muted = true;
      this.videoA.muted = this.audioMode !== 'a';
      this.videoB.muted = this.audioMode !== 'b';
    }
  }

  setLoop(enabled) {
    this.loop = Boolean(enabled);
    this._syncUI();
  }

  toggleLoop() {
    this.setLoop(!this.loop);
  }

  _loopBoundsSec() {
    const total = this.totalDurationSec();
    if (!this.leadInActive() && this.kind === 'box') {
      const comp = this.effectiveCompRange();
      if (comp?.isSubRange) {
        const lo = clamp(comp.inFrame / this.fps, 0, total);
        const hi = clamp(comp.outFrame / this.fps, lo + (1 / this.fps), total);
        return {startSec: lo, endSec: hi};
      }
    }
    return {startSec: 0, endSec: total};
  }

  _leadInSpeed() {
    const raw = Number(this.leadIn?.speed);
    return Number.isFinite(raw) && raw > 0 ? raw : 1;
  }

  _leadInReverse() {
    return Boolean(this.leadIn?.reverse);
  }

  _leadTimeForCursor(virtualSec) {
    const speed = this._leadInSpeed();
    const cur = Math.max(0, Number(virtualSec) || 0);
    if (this._leadInReverse()) {
      return clamp(this.leadIn.endSec - cur * speed, this.leadIn.startSec, this.leadIn.endSec);
    }
    return clamp(this.leadIn.startSec + cur * speed, this.leadIn.startSec, this.leadIn.endSec);
  }

  _cursorForLeadTime(leadTime) {
    const speed = this._leadInSpeed();
    const t = Number(leadTime) || 0;
    if (this._leadInReverse()) {
      return clamp((this.leadIn.endSec - t) / speed, 0, this.seamSec());
    }
    return clamp((t - this.leadIn.startSec) / speed, 0, this.seamSec());
  }

  _applyLeadInPlaybackRate() {
    const rate = clampPlaybackRate(this._leadInSpeed());
    const preserve = this.leadIn?.pitchPreserve !== false;
    for (const lv of [this.leadVideoA, this.leadVideoB]) {
      if (!lv) continue;
      try {
        setMockMediaProp(lv, 'defaultPlaybackRate', rate);
        setMockMediaProp(lv, 'playbackRate', rate);
      } catch { /* ignore */ }
      applyVideoPitchPreserve(lv, preserve);
    }
  }

  _stopLeadInPlayback() {
    if (this._leadReverseStepper) {
      this._leadReverseStepper.stop();
      this._leadReverseStepper = null;
    }
    pauseMedia(this.leadVideoA);
    pauseMedia(this.leadVideoB);
  }

  _startLeadInPlayback() {
    this._applyLeadInPlaybackRate();
    if (this._leadInReverse()) {
      if (this._leadReverseStepper) {
        this._leadReverseStepper.stop();
        this._leadReverseStepper = null;
      }
      pauseMedia(this.leadVideoA);
      pauseMedia(this.leadVideoB);
      const startAt = this._leadTimeForCursor(this.cursorSec);
      const stepper = createReverseVideoStepper(this.leadVideoA, {
        startSec: this.leadIn.startSec,
        endSec: this.leadIn.endSec,
        getRate: () => this._leadInSpeed(),
        fps: this.leadIn.fps || this.fps,
        loop: false,
        isActive: () => !this._closed && this.playing && this.inLeadInPhase,
        onFrame: (sec) => {
          if (this.mode === 'side') seekMedia(this.leadVideoB, sec);
          this.cursorSec = this._cursorForLeadTime(sec);
          this._syncUI();
        },
        onEnded: () => {
          if (!this._closed && this.playing && this.inLeadInPhase) {
            this._enterTakePhaseFromLeadIn();
          }
        },
      });
      this._leadReverseStepper = stepper;
      stepper.start(startAt);
      return;
    }
    if (this._leadReverseStepper) {
      this._leadReverseStepper.stop();
      this._leadReverseStepper = null;
    }
    playMedia(this.leadVideoA);
    if (this.mode === 'side') playMedia(this.leadVideoB);
    else pauseMedia(this.leadVideoB);
  }

  play() {
    if (this._closed) return;
    const {startSec, endSec} = this._loopBoundsSec();
    if (this.cursorSec >= endSec - END_EPSILON_SEC || this.cursorSec < startSec - END_EPSILON_SEC) {
      this.seek(startSec);
    }
    this.playing = true;
    if (this.inLeadInPhase) {
      pauseMedia(this.videoA);
      pauseMedia(this.videoB);
      seekMedia(this.videoA, this.takeEntrySec());
      seekMedia(this.videoB, this.takeEntrySec());
      this._applyAudioMuteState();
      this._startLeadInPlayback();
    } else {
      this._stopLeadInPlayback();
      this._applyAudioMuteState();
      playMedia(this.videoA);
      playMedia(this.videoB);
    }
    this._startRaf();
    this._syncUI();
  }

  pause() {
    this.playing = false;
    this._stopRaf();
    this._stopLeadInPlayback();
    for (const v of [this.videoA, this.videoB]) {
      pauseMedia(v);
    }
    this._syncUI();
  }

  togglePlay() {
    if (this.playing) this.pause();
    else this.play();
  }

  seek(virtualSec, {keepPlaying = false} = {}) {
    const total = this.totalDurationSec();
    const target = clamp(Number(virtualSec) || 0, 0, total);
    this.cursorSec = target;
    const seam = this.seamSec();
    const entrySec = this.takeEntrySec();

    if (this.leadInActive() && target < seam - 1e-5) {
      this.inLeadInPhase = true;
      const leadTime = this._leadTimeForCursor(target);
      if (!keepPlaying) this._stopLeadInPlayback();
      seekMedia(this.leadVideoA, leadTime);
      seekMedia(this.leadVideoB, leadTime);
      this._applyLeadInPlaybackRate();
      pauseMedia(this.videoA);
      pauseMedia(this.videoB);
      seekMedia(this.videoA, entrySec);
      seekMedia(this.videoB, entrySec);
      this._applyAudioMuteState();
      if (keepPlaying) {
        this.playing = true;
        this._startLeadInPlayback();
        this._startRaf();
      }
    } else {
      this.inLeadInPhase = false;
      this._stopLeadInPlayback();
      const takeSec = entrySec + Math.max(0, target - seam);
      seekMedia(this.videoA, takeSec);
      seekMedia(this.videoB, takeSec);
      this._applyAudioMuteState();
      if (keepPlaying) {
        this.playing = true;
        playMedia(this.videoA);
        playMedia(this.videoB);
        this._startRaf();
      }
    }
    this._syncUI();
  }

  stepFrames(deltaFrames) {
    const step = Math.trunc(Number(deltaFrames) || 0);
    if (!step) return;
    this.pause();
    const fps = this.fps;
    const maxFrame = Math.max(0, Math.round(this.totalDurationSec() * fps));
    const curFrame = Math.round(this.cursorSec * fps);
    const nextFrame = clamp(curFrame + step, 0, maxFrame);
    this.seek(nextFrame / fps);
  }

  _enterTakePhaseFromLeadIn() {
    const seam = this.seamSec();
    const entrySec = this.takeEntrySec();
    this.inLeadInPhase = false;
    this.cursorSec = seam;
    this._stopLeadInPlayback();
    seekMedia(this.videoA, entrySec);
    seekMedia(this.videoB, entrySec);
    this._applyAudioMuteState();
    if (this.playing) {
      playMedia(this.videoA);
      playMedia(this.videoB);
    }
    this._syncUI();
  }

  _handlePlaybackReachedEnd() {
    const {startSec, endSec} = this._loopBoundsSec();
    if (this.loop) {
      this.seek(startSec, {keepPlaying: true});
    } else {
      this.pause();
      this.seek(endSec);
    }
  }

  syncFromMedia() {
    if (!this.playing) return;
    if (this.inLeadInPhase) {
      if (this._leadReverseStepper?.isRunning?.()) return;
      const t = Number(this.leadVideoA.currentTime) || 0;
      if (this.mode === 'side' && Math.abs((this.leadVideoB.currentTime || 0) - t) > DRIFT_TOLERANCE_SEC) {
        seekMedia(this.leadVideoB, t);
      }
      if (this._leadInReverse()) {
        if (t <= this.leadIn.startSec + END_EPSILON_SEC) {
          this._enterTakePhaseFromLeadIn();
          return;
        }
      } else if (t >= this.leadIn.endSec - END_EPSILON_SEC || this.leadVideoA.ended) {
        this._enterTakePhaseFromLeadIn();
        return;
      }
      this.cursorSec = this._cursorForLeadTime(t);
      this._syncUI();
      return;
    }

    const seam = this.seamSec();
    const entrySec = this.takeEntrySec();
    const primaryTime = (!this.videoA.ended || this.videoB.ended)
      ? (Number(this.videoA.currentTime) || 0)
      : (Number(this.videoB.currentTime) || 0);

    if (!this.videoA.ended && !this.videoB.ended) {
      const drift = Math.abs((Number(this.videoB.currentTime) || 0) - (Number(this.videoA.currentTime) || 0));
      if (drift > DRIFT_TOLERANCE_SEC) {
        seekMedia(this.videoB, primaryTime);
      }
    }

    this.cursorSec = clamp(seam + Math.max(0, primaryTime - entrySec), seam, this.totalDurationSec());
    const {endSec} = this._loopBoundsSec();
    if (this.cursorSec >= endSec - END_EPSILON_SEC) {
      this._handlePlaybackReachedEnd();
      return;
    }
    this._syncUI();
  }

  markIn(frame = this.currentTakeFrame()) {
    if (this.kind !== 'box') return;
    const total = this.totalTakeFrames();
    const f = clamp(Math.round(Number(frame) || 0), 0, Math.max(0, total - 1));
    this.inFrame = f;
    if (Number.isInteger(this.outFrame) && this.outFrame <= f) {
      this.outFrame = Math.min(total, f + 1);
    }
    this._hasCustomModalRange = true;
    this._syncUI();
  }

  markOut(frame = this.currentTakeFrame()) {
    if (this.kind !== 'box') return;
    const total = this.totalTakeFrames();
    const f = clamp(Math.round(Number(frame) || 0), 1, total);
    this.outFrame = f;
    if (Number.isInteger(this.inFrame) && this.inFrame >= f) {
      this.inFrame = Math.max(0, f - 1);
    }
    this._hasCustomModalRange = true;
    this._syncUI();
  }

  clearRange() {
    this.inFrame = null;
    this.outFrame = null;
    this._hasCustomModalRange = true;
    this._syncUI();
  }

  async rateTake(slot, starNumber) {
    const candidate = slot === 'b' ? this.takeB : this.takeA;
    if (!candidate?.take?.created || this.editor?.host?.projectAttached === true) return null;
    const current = Number(candidate.take.rating) || 0;
    const nextRating = starNumber === current ? 0 : clamp(Math.round(starNumber), 0, 5);
    candidate.take.rating = nextRating;
    this._syncUI();

    if (typeof this.panel?.rate === 'function') {
      await this.panel.rate(this.section, candidate.take, nextRating, candidate.take.tag ?? '');
      if (this.section?.note?.problem) {
        candidate.take.rating = current;
        this._setBanner(this.section.note.text, 'error');
      }
    } else if (typeof this.editor?.host?.takes === 'function') {
      const res = await this.editor.host.takes('rate', {
        created: candidate.take.created,
        rating: nextRating,
        tag: candidate.take.tag ?? '',
      });
      if (!res?.ok) {
        candidate.take.rating = current;
        this._setBanner(res?.error ?? 'Unable to save take rating.', 'error');
      }
    }
    this._syncUI();
    return candidate.take.rating;
  }

  _useTakeBDisabledReason() {
    if (this.usingInFlight) return 'Switching take…';
    if (!this.takeB) return 'Choose a Take B to use.';
    if (this.takeB.isActive) return 'Take B is already the active take.';
    if (this.editor?.host?.projectAttached === true) return 'Takes cannot be switched in an attached project.';
    const off = this._busyOffReason();
    if (off) return off;
    if (!this.takeB.usable) return `Can’t be used: ${this.takeB.why || 'incompatible with neighbours'}`;
    return '';
  }

  async useTakeB({confirmed = false} = {}) {
    const disabledReason = this._useTakeBDisabledReason();
    if (disabledReason) return {ok: false, reason: disabledReason};

    const warnings = this.kind === 'box'
      ? (this.panel?.list?.found?.box?.warnings ?? [])
      : [];
    if (warnings.length > 0 && !confirmed) {
      this.confirmWarnings = warnings;
      this.bannerMessage = warnings.join(' ');
      this.bannerKind = 'warn';
      this._syncUI();
      return {ok: false, pendingConfirm: true, warnings};
    }

    this.confirmWarnings = null;
    this.usingInFlight = true;
    this._syncUI();

    // Release open <video> handles before backend swaps/renames MP4 files on Windows.
    this.pause();
    this._releaseVideoSources();

    try {
      await this.panel?.use?.(this.section, this.takeB.take);
    } catch (error) {
      this.usingInFlight = false;
      this._loadSelectedSources();
      this._setBanner(error?.message ?? String(error), 'error');
      return {ok: false, error: error?.message ?? String(error)};
    }

    this.usingInFlight = false;
    if (this.section?.note?.problem) {
      this._loadSelectedSources();
      this._setBanner(this.section.note.text, 'error');
      return {ok: false, error: this.section.note.text};
    }

    this.close();
    return {ok: true};
  }

  confirmUseTakeB() {
    return this.useTakeB({confirmed: true});
  }

  cancelConfirmUse() {
    this.confirmWarnings = null;
    this.bannerMessage = '';
    this.bannerKind = '';
    this._syncUI();
  }

  _compDisabledReason() {
    if (this.kind !== 'box') return 'Take range comping is only available for Clip takes.';
    if (this.editor?.host?.projectAttached === true) return 'Comping is unavailable in an attached project.';
    if (this.editor?.readOnly?.length > 0) {
      return model.readOnlyNote?.(this.editor.readOnly) || 'This Timeline is read-only.';
    }
    if (this.editor?.promptDraftsReady?.() === false) return 'Finish editing prompt drafts first.';
    if (!this.takeB || this.takeB.isActive || !this.takeB.take?.created) {
      return 'Select a saved take in slot B to send to Comp.';
    }
    if (!(this.totalTakeFrames() > 0)) return 'Clip has no rendered frame count.';
    return '';
  }

  sendRangeToComp() {
    const reason = this._compDisabledReason();
    if (reason) return null;

    const comp = this.effectiveCompRange();
    if (!comp) return null;

    if (!this._hasCustomModalRange && typeof this.panel?.addToComp === 'function') {
      const patchId = this.panel.addToComp(this.section, this.takeB.take);
      if (patchId) {
        this._setBanner(`Added Take B to comp (f${comp.inFrame}–f${comp.outFrame}).`, '');
      } else if (this.section?.note?.problem) {
        this._setBanner(this.section.note.text, 'error');
      }
      return patchId;
    }

    const editor = this.editor;
    const bIdx = this.boxIndex;
    if (!editor?.state || bIdx < 0) return null;
    try {
      const outcome = commitWithUndoToast(editor, () => model.addPatch(editor.state, bIdx, {
        kind: 'take',
        in_frame: comp.inFrame,
        out_frame: comp.outFrame,
        source_take: this.takeB.take.created,
      }, {bypassOverlapping: true}), {
        toast: () => `Added Take B to comp on Clip ${bIdx + 1} (f${comp.inFrame}–f${comp.outFrame})`,
      });
      if (!outcome.committed) return null;
      const patchId = outcome.result;
      const msg = `Added take rendered ${whenStamp(this.takeB.take.created)} to comp (f${comp.inFrame}–f${comp.outFrame}).`;
      this.panel?.setNote?.(this.section, this.boxId, msg);
      this._setBanner(msg, '');
      return patchId;
    } catch (error) {
      const msg = error?.message ?? String(error);
      this.panel?.setNote?.(this.section, this.boxId, msg, true);
      this._setBanner(msg, 'error');
      return null;
    }
  }

  _setBanner(text, kind = '') {
    this.confirmWarnings = null;
    this.bannerMessage = text ?? '';
    this.bannerKind = kind;
    this._syncUI();
  }

  _shortcutMode() {
    const studioRoot = this.section?.root?.closest?.('.h3cx-studio')
      ?? this.editor?.root?.closest?.('.h3cx-studio')
      ?? (typeof document !== 'undefined' ? document.querySelector?.('.h3cx-studio') : null);
    if (studioRoot?.dataset?.shortcutMode) {
      return normalizeShortcutMode(studioRoot.dataset.shortcutMode);
    }
    if (typeof this.editor?.host?.shortcutMode === 'function') {
      return normalizeShortcutMode(this.editor.host.shortcutMode());
    }
    return loadShortcutPrefs().mode;
  }

  _onKeydown(event, {fromDocument = false} = {}) {
    // NEVER hijack Tab — allow native / createModalFocusManager Tab focus navigation (WCAG 2.1.1 / 2.1.2).
    if (event.key === 'Tab') return;

    if (fromDocument) event.stopImmediatePropagation?.();
    event.stopPropagation?.();

    const tag = String(event.target?.tagName ?? '').toUpperCase();
    const inputType = String(event.target?.type ?? '').toLowerCase();
    const inRange = tag === 'INPUT' && inputType === 'range';
    const inSelect = tag === 'SELECT';
    const inEditable = !inRange && isEditableTarget(event.target);
    const isSliderHandle = event.target === this.curtainHandle;

    if (event.key === 'Escape') {
      event.preventDefault?.();
      if (this.confirmWarnings) this.cancelConfirmUse();
      else this.close();
      return;
    }
    if (inEditable) return;

    // Play / Pause via Space (non-character shortcut: active in all shortcut modes)
    if ((event.key === ' ' || event.code === 'Space') && !event.ctrlKey && !event.altKey && !event.metaKey && !inSelect) {
      event.preventDefault?.();
      this.togglePlay();
      return;
    }

    // Clear range via Alt+X (modifier shortcut: active in all shortcut modes)
    if (matchesAltShortcut(event, 'x', 'KeyX')) {
      event.preventDefault?.();
      this.clearRange();
      return;
    }

    // Non-character Arrow stepping (active in all shortcut modes outside sliders/selects)
    if (!event.ctrlKey && !event.metaKey && !event.altKey && !inSelect && !inRange && !isSliderHandle) {
      if (event.key === 'ArrowLeft') {
        event.preventDefault?.();
        this.stepFrames(event.shiftKey ? -17 : -1);
        return;
      }
      if (event.key === 'ArrowRight') {
        event.preventDefault?.();
        this.stepFrames(event.shiftKey ? 17 : 1);
        return;
      }
    }

    if (inSelect) return;

    // Character shortcuts respect WCAG 2.2 SC 2.1.4 shortcutMode ('single' | 'modifier' | 'off')
    const mode = this._shortcutMode();
    if (mode === 'off') return;

    if (matchesCharacterShortcut(event, {key: 'f', code: 'KeyF', allowShiftInSingle: false}, mode)) {
      event.preventDefault?.();
      this.flipAB();
    } else if (matchesCharacterShortcut(event, {key: ',', altKeyChar: '<', code: 'Comma', allowShiftInSingle: false}, mode)) {
      event.preventDefault?.();
      this.stepFrames(-1);
    } else if (matchesCharacterShortcut(event, {key: '.', altKeyChar: '>', code: 'Period', allowShiftInSingle: false}, mode)) {
      event.preventDefault?.();
      this.stepFrames(1);
    } else if (matchesCharacterShortcut(event, {key: '<', altKeyChar: ',', code: 'Comma', requireShiftInSingle: true, allowUnshiftedExactKey: true, singleOnly: true}, mode)) {
      event.preventDefault?.();
      this.stepFrames(-17);
    } else if (matchesCharacterShortcut(event, {key: '>', altKeyChar: '.', code: 'Period', requireShiftInSingle: true, allowUnshiftedExactKey: true, singleOnly: true}, mode)) {
      event.preventDefault?.();
      this.stepFrames(17);
    } else if (matchesCharacterShortcut(event, {key: '1', code: 'Digit1', allowShiftInSingle: false}, mode)) {
      event.preventDefault?.();
      this.setMode('side');
    } else if (matchesCharacterShortcut(event, {key: '2', code: 'Digit2', allowShiftInSingle: false}, mode)) {
      event.preventDefault?.();
      this.setMode('wipe');
    } else if (matchesCharacterShortcut(event, {key: '3', code: 'Digit3', allowShiftInSingle: false}, mode)) {
      event.preventDefault?.();
      this.setMode('flip');
    } else if (matchesCharacterShortcut(event, {key: 's', code: 'KeyS', allowShiftInSingle: false}, mode)) {
      event.preventDefault?.();
      this.swapAB();
    } else if (matchesCharacterShortcut(event, {key: 'l', code: 'KeyL', allowShiftInSingle: false}, mode)) {
      event.preventDefault?.();
      this.toggleLoop();
    } else if (matchesCharacterShortcut(event, {key: 'p', code: 'KeyP', allowShiftInSingle: false, modifierKey: 'a', modifierCode: 'KeyA'}, mode)) {
      event.preventDefault?.();
      this.toggleLeadIn();
    } else if (matchesCharacterShortcut(event, {key: 'm', code: 'KeyM', allowShiftInSingle: false}, mode)) {
      event.preventDefault?.();
      this.setAudioMode(this.audioMode === 'mute' ? 'a' : 'mute');
    } else if (matchesCharacterShortcut(event, {key: 'i', code: 'KeyI', allowShiftInSingle: false}, mode)) {
      event.preventDefault?.();
      this.markIn();
    } else if (matchesCharacterShortcut(event, {key: 'o', code: 'KeyO', allowShiftInSingle: false}, mode)) {
      event.preventDefault?.();
      this.markOut();
    }
  }

  _syncSelectOptions(selectEl, selectedIndex) {
    const sig = this.candidates.map((c) => `${c.key}:${c.take?.rating ?? 0}:${c.take?.tag ?? ''}`).join('|');
    if (selectEl._optionsSig !== sig) {
      selectEl._optionsSig = sig;
      const opts = this.candidates.map((c, idx) => {
        const opt = el('option', null, describeCandidate(c));
        opt.value = String(idx);
        return opt;
      });
      selectEl.replaceChildren(...opts);
    }
    selectEl.value = String(selectedIndex);
  }

  _syncStars(wrapEl, starBtns, candidate) {
    const hidden = this.editor?.host?.projectAttached === true || !candidate?.take?.created;
    wrapEl.hidden = hidden;
    if (hidden) return;
    const rating = Number(candidate.take.rating) || 0;
    for (let i = 0; i < starBtns.length; i += 1) {
      const n = i + 1;
      const btn = starBtns[i];
      const pressed = n <= rating;
      setText(btn, pressed ? '★' : '☆');
      btn.setAttribute('aria-pressed', String(pressed));
      const tip = n === rating ? 'Clear the rating' : `Rate ${n} of 5`;
      btn.title = tip;
      btn.setAttribute('aria-label', tip);
    }
  }

  _syncUI() {
    setText(this.titleEl, this._headerTitle());

    // Phase pill & lead-in button
    if (this.leadInActive()) {
      this.phasePill.hidden = false;
      this.phasePill.classList.toggle('is-leadin', this.inLeadInPhase);
      setText(
        this.phasePill,
        this.inLeadInPhase
          ? `Lead-in · Clip ${this.leadIn.clipNumber} → Cut`
          : `After Cut · Clip ${this.leadIn.clipNumber} → A/B`,
      );
    } else {
      this.phasePill.hidden = true;
    }

    this.leadInBtn.disabled = !this.leadIn.available;
    this.leadInBtn.setAttribute('aria-pressed', String(this.leadInActive()));
    this.leadInBtn.title = this.leadIn.available
      ? `Play last ${this.leadIn.durationSec.toFixed(1)}s of Clip ${this.leadIn.clipNumber} into both Take A and Take B across the cut (P)`
      : (this.leadIn.reason || 'No preceding clip available for lead-in');

    // Mode tabs
    for (const [m, btn] of this.modeButtons.entries()) {
      btn.setAttribute('aria-pressed', String(this.mode === m));
    }

    // Slot selectors, metadata, and inline stars
    this._syncSelectOptions(this.selectA, this.indexA);
    this._syncSelectOptions(this.selectB, this.indexB);
    setText(this.metaA, this.takeA?.isActive ? 'Active in timeline' : (this.takeA?.usable ? 'Saved take' : `Unusable: ${this.takeA?.why}`));
    setText(this.metaB, this.takeB?.isActive ? 'Active in timeline' : (this.takeB?.usable ? 'Can be used' : `Unusable: ${this.takeB?.why}`));
    this._syncStars(this.starsWrapA, this.starBtnsA, this.takeA);
    this._syncStars(this.starsWrapB, this.starBtnsB, this.takeB);

    // Banner
    const showConfirm = Array.isArray(this.confirmWarnings) && this.confirmWarnings.length > 0;
    this.bannerEl.hidden = !showConfirm && !this.bannerMessage;
    this.bannerEl.classList.toggle('is-warn', this.bannerKind === 'warn' || showConfirm);
    this.bannerEl.classList.toggle('is-error', this.bannerKind === 'error');
    setText(this.bannerTextEl, this.bannerMessage);
    this.bannerActionsEl.hidden = !showConfirm;

    // Stage layout: side | wipe | flip
    this.viewport.dataset.mode = this.mode;
    if (this.mode === 'side') {
      this.paneA.hidden = false;
      this.paneB.hidden = false;
      this.paneB.style.clipPath = '';
      this.curtainEl.hidden = true;
      this.overlayBar.hidden = true;
    } else if (this.mode === 'wipe') {
      this.paneA.hidden = false;
      this.paneB.hidden = false;
      const pct = Number(this.wipePercent.toFixed(2));
      this.paneB.style.clipPath = `inset(0 0 0 ${pct}%)`;
      this.curtainEl.hidden = this.inLeadInPhase;
      this.curtainEl.style.left = `${pct}%`;
      this.curtainHandle.setAttribute('aria-valuenow', String(Math.round(pct)));
      this.overlayBar.hidden = false;
      this.wipeRangeLabel.hidden = false;
      this.wipeRange.hidden = false;
      this.flipToggleBtn.hidden = true;
      setText(this.wipeRangeLabel, `Wipe ${Math.round(pct)}%`);
      this.wipeRange.value = String(pct);
    } else {
      // Rapid A/B Flip
      this.paneA.hidden = this.flipSide !== 'a';
      this.paneB.hidden = this.flipSide !== 'b';
      this.paneB.style.clipPath = '';
      this.curtainEl.hidden = true;
      this.overlayBar.hidden = false;
      this.wipeRangeLabel.hidden = true;
      this.wipeRange.hidden = true;
      this.flipToggleBtn.hidden = false;
      const flipHint = this._shortcutMode() === 'modifier' ? 'Alt+Shift+F' : this._shortcutMode() === 'off' ? '' : 'F';
      setText(this.flipToggleBtn, flipHint ? `Showing ${this.flipSide.toUpperCase()} · Flip (${flipHint})` : `Showing ${this.flipSide.toUpperCase()} · Flip`);
    }

    // Lead-in overlays & corner badges
    const showLeadA = this.leadInActive() && this.inLeadInPhase;
    const showLeadB = showLeadA && this.mode === 'side';
    if (this.mode === 'flip' && showLeadA) {
      // Ensure leadWrapA is visible regardless of which flipSide was last active
      this.paneA.hidden = false;
      this.paneB.hidden = true;
    }
    this.leadWrapA.hidden = !showLeadA;
    this.leadWrapB.hidden = !showLeadB;
    if (showLeadA) {
      const rem = Math.max(0, this.seamSec() - this.cursorSec);
      const tagText = `Lead-in: Clip ${this.leadIn.clipNumber} (−${rem.toFixed(2)}s to cut)`;
      setText(this.leadTagA, tagText);
      setText(this.leadTagB, tagText);
    }

    const flipCornerHint = this._shortcutMode() === 'modifier' ? ' (Alt+Shift+F to flip)' : this._shortcutMode() === 'off' ? '' : ' (F to flip)';
    setText(
      this.cornerA,
      this.mode === 'flip'
        ? `A · ${this.takeA ? describeCandidate(this.takeA) : ''}${flipCornerHint}`
        : `A · ${this.takeA ? describeCandidate(this.takeA) : ''}`,
    );
    setText(
      this.cornerB,
      this.mode === 'flip'
        ? `B · ${this.takeB ? describeCandidate(this.takeB) : ''}${flipCornerHint}`
        : `B · ${this.takeB ? describeCandidate(this.takeB) : ''}`,
    );

    // Scrubber, CUT marker, and [In, Out] highlight
    const total = this.totalDurationSec();
    const seam = this.seamSec();
    this.scrubber.max = String(Number(total.toFixed(4)));
    this.scrubber.value = String(Number(clamp(this.cursorSec, 0, total).toFixed(4)));
    if (this.leadInActive() && total > 0) {
      this.cutTickEl.hidden = false;
      this.cutTickEl.style.left = `${((seam / total) * 100).toFixed(2)}%`;
    } else {
      this.cutTickEl.hidden = true;
    }

    const comp = this.effectiveCompRange();
    if (comp?.isSubRange && total > 0) {
      const entrySec = this.takeEntrySec();
      const startVirtual = clamp(seam + (comp.inFrame / this.fps) - entrySec, seam, total);
      const endVirtual = clamp(seam + (comp.outFrame / this.fps) - entrySec, startVirtual, total);
      this.rangeFillEl.hidden = false;
      this.rangeFillEl.style.left = `${((startVirtual / total) * 100).toFixed(2)}%`;
      this.rangeFillEl.style.width = `${(((endVirtual - startVirtual) / total) * 100).toFixed(2)}%`;
    } else {
      this.rangeFillEl.hidden = true;
    }

    // Play/Pause, Loop & Timecode
    this.playBtn.setAttribute('aria-pressed', String(this.playing));
    withIcon(this.playBtn, this.playing ? 'pause' : 'play', this.playing ? 'Pause' : 'Play', {text: true});
    this.playBtn.title = 'Play / Pause synchronized takes (Space)';
    if (typeof document === 'undefined' || typeof document.createElementNS !== 'function') {
      setText(this.playBtn, this.playing ? 'Pause' : 'Play');
    }

    this.loopBtn.setAttribute('aria-pressed', String(this.loop));

    if (this.leadInActive() && this.inLeadInPhase) {
      const rem = Math.max(0, seam - this.cursorSec);
      setText(this.timecodeEl, `PRE −${formatClock(rem, this.fps)} · Clip ${this.leadIn.clipNumber}`);
    } else {
      const takeLocalSec = this.takeEntrySec() + Math.max(0, this.cursorSec - seam);
      const f = this.currentTakeFrame();
      setText(this.timecodeEl, `${formatClock(takeLocalSec, this.fps)} · f${f} / f${this.totalTakeFrames()}`);
    }

    // Audio Solo buttons
    for (const [aMode, btn] of this.audioButtons.entries()) {
      btn.setAttribute('aria-pressed', String(this.audioMode === aMode));
    }

    // Range & Editorial Decision buttons
    this.rangeGroup.hidden = this.kind !== 'box';
    if (comp?.isSubRange) {
      this.rangePillEl.hidden = false;
      setText(this.rangePillText, `f${comp.inFrame}–f${comp.outFrame}`);
    } else {
      this.rangePillEl.hidden = true;
    }

    const compOff = this._compDisabledReason();
    const compLabel = comp?.isSubRange
      ? `Send f${comp.inFrame}–f${comp.outFrame} to Comp`
      : 'Send [In, Out] to Comp';
    this.compBtn.disabled = Boolean(compOff);
    withIcon(this.compBtn, 'layers', compLabel, {text: true});
    if (typeof document === 'undefined' || typeof document.createElementNS !== 'function') {
      setText(this.compBtn, compLabel);
    }
    this.compBtn.title = compOff || 'Layer Take B over the marked [In, Out] range (or visible clip) with zero GPU render';

    const useOff = this._useTakeBDisabledReason();
    this.useBBtn.disabled = Boolean(useOff);
    this.useBBtn.title = useOff || 'Put Take B in place as the active take';
  }
}

export function openTakeCompare(section, options = {}) {
  if (!canCompareTakes(section, options.part ?? null)) return null;
  const modal = new TakeCompareModal(section, options);
  return modal.open();
}
