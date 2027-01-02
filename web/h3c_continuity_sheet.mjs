// Multi-scene visual continuity contact sheet, pinned scene-root drift comparison rail,
// and self-contained printable HTML/PDF storyboard & continuity audit report.
// Plain DOM without ComfyUI imports or innerHTML so Node tests run directly with fake_dom.mjs.
import { ensureThemeStyle } from './h3c_theme.mjs?v=51de5e61ad5a';
import { createModalFocusManager } from './h3c_focus_trap.mjs?v=b350e23a78be';
import * as model from './h3c_timeline_model.mjs?v=464af6da0b19';
import * as tracks from './h3c_tracks.mjs?v=9ff01949afc2';
import { promptSections, promptShots } from './h3c_prompt_sections.mjs?v=1f35473e5668';
import { endpointGuide, endpointReference } from './h3c_shot_preview.mjs?v=464af6da0b19';
import { commitWithUndoToast, isEditorReadOnly } from './h3c_history.mjs?v=1a2630e754ae';
import { CONTINUITY_SHEET_COPY } from './h3c_copy.mjs?v=57ebc74834cd';

export const STYLE_ID = 'h3c-continuity-sheet-style';
export const FILTER_MODES = ['all', 'flagged', 'current_scene'];

const LIGHTNESS_THRESHOLD = 4.5;
const DELTA_E_THRESHOLD = 8.0;
const VIGNETTE_THRESHOLD = 0.15;
const VIGNETTE_STEP_THRESHOLD = 0.08;

const MEMORY_LABELS = {
  off: 'Off',
  scene: 'Same scene',
  scene_tail: 'Scene tail',
  selected: 'Selected moments',
  cast: 'Cast',
};

const STUDIO_SHORTCUT_KEYS = new Set([
  ' ', 's', 'm', 'j', 'k', 'l', 'i', 'o', 'f', 'delete', 'backspace', 'home', 'end',
]);

let dialogSeq = 0;
let activeOpenSheet = null;
const boundCaptureTargets = new WeakSet();

const CSS = `
.h3ck-head { flex-wrap: wrap; }
.h3ccs-dialog:not([open]) { display: none !important; }
.h3ccs-dialog[open] {
  position: fixed; inset: 0; margin: auto; padding: 0;
  width: min(1240px, calc(100vw - 28px)); max-width: calc(100vw - 28px);
  height: min(860px, calc(100dvh - 28px)); max-height: calc(100dvh - 28px);
  display: flex; flex-direction: column; overflow: hidden;
  background: var(--h3c-bg); color: var(--h3c-text);
  border: 1px solid var(--h3c-border); border-radius: var(--h3c-dialog-radius);
  font: 13px/1.45 system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  box-shadow: var(--h3c-dialog-shadow);
}
.h3ccs-dialog:modal { overscroll-behavior: contain; }
.h3ccs-dialog::backdrop {
  background: var(--h3c-backdrop);
  backdrop-filter: var(--h3c-backdrop-blur);
  overscroll-behavior: contain;
}
.h3ccs-dialog * { box-sizing: border-box; }
.h3ccs-dialog [hidden] { display: none !important; }

.h3ccs-head {
  flex: 0 0 auto; display: flex; align-items: flex-start; justify-content: space-between; gap: 12px;
  padding: 14px 18px 12px; border-bottom: 1px solid var(--h3c-border); background: var(--h3c-surface-low);
}
.h3ccs-head-main { min-width: 0; display: flex; flex-direction: column; gap: 3px; }
.h3ccs-title { margin: 0; font-size: 16px; font-weight: 650; line-height: 1.25; color: var(--h3c-text-strong); }
.h3ccs-subtitle { margin: 0; font-size: 12px; color: var(--h3c-text-muted); font-variant-numeric: tabular-nums; }
.h3ccs-head-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; flex-shrink: 0; }

.h3ccs-btn {
  display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  min-height: 30px; padding: 4px 11px;
  border: 1px solid var(--h3b-line); border-radius: var(--h3c-control-radius);
  background: var(--h3b-bg); color: var(--h3b-text);
  font: 500 12px/1.25 inherit; white-space: nowrap; cursor: pointer;
  transition: background-color 120ms ease, border-color 120ms ease, color 120ms ease;
}
.h3ccs-btn:hover:not(:disabled) { background: var(--h3b-hover); border-color: var(--h3b-hover-line); color: var(--h3c-text-on-accent); }
.h3ccs-btn:disabled { opacity: 0.48; cursor: default; }
.h3ccs-btn:focus-visible, .h3ccs-pill:focus-visible, .h3ccs-close:focus-visible {
  outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset, 1px);
}
.h3ccs-btn-primary {
  background: var(--h3b-accent); border-color: var(--h3b-accent-line); color: var(--h3c-text-on-accent);
}
.h3ccs-btn-primary:hover:not(:disabled) {
  background: var(--h3b-accent-hover); border-color: var(--h3b-accent-hover-line);
}
.h3ccs-close {
  display: inline-flex; align-items: center; justify-content: center;
  min-width: 30px; min-height: 30px; padding: 0 8px;
  border: 1px solid transparent; border-radius: var(--h3c-control-radius);
  background: transparent; color: var(--h3c-text-muted); font-size: 18px; line-height: 1; cursor: pointer;
}
.h3ccs-close:hover { background: var(--h3c-surface-hover); color: var(--h3c-text-strong); }

.h3ccs-toolbar {
  flex: 0 0 auto; display: flex; align-items: center; justify-content: space-between; gap: 10px 14px;
  flex-wrap: wrap; padding: 9px 18px; border-bottom: 1px solid var(--h3c-border-subtle); background: var(--h3c-surface-low);
}
.h3ccs-filters { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.h3ccs-pill {
  display: inline-flex; align-items: center; gap: 6px;
  min-height: 28px; padding: 3px 11px;
  border: 1px solid var(--h3b-line); border-radius: 999px;
  background: var(--h3c-surface); color: var(--h3c-text);
  font: 500 12px/1.25 inherit; cursor: pointer; white-space: nowrap;
}
.h3ccs-pill:hover:not(:disabled) { border-color: var(--h3b-hover-line); color: var(--h3c-text-strong); }
.h3ccs-pill[aria-pressed="true"] {
  background: var(--h3b-pressed); border-color: var(--h3b-accent-line); color: var(--h3c-text-strong);
}
.h3ccs-pin-toggle[aria-pressed="true"] {
  background: var(--h3b-pressed); border-color: var(--h3c-focus-color); color: var(--h3c-text-strong);
  box-shadow: inset 0 0 0 1px var(--h3b-pressed-line);
}
.h3ccs-toolbar-right { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-left: auto; }
.h3ccs-counter { font-size: 12px; color: var(--h3c-text-muted); font-variant-numeric: tabular-nums; }
.h3ccs-status { font-size: 12px; color: var(--h3c-accent-muted); }
.h3ccs-status.is-error { color: var(--h3c-danger-text); }

.h3ccs-body {
  flex: 1 1 auto; min-height: 0; overflow-y: auto;
  display: flex; flex-direction: column; gap: 18px; padding: 16px 18px 20px;
}
.h3ccs-empty {
  padding: 28px 20px; border: 1px dashed var(--h3c-border-strong); border-radius: 8px;
  background: var(--h3c-surface-low); color: var(--h3c-text-muted); text-align: center; font-size: 13px;
}
.h3ccs-empty-error {
  display: flex; flex-direction: column; align-items: center; gap: 10px;
}

.h3ccs-scene {
  display: flex; flex-direction: column; gap: 10px;
  padding: 12px 14px 14px; border: 1px solid var(--h3c-border); border-radius: 9px; background: var(--h3c-surface-low);
}
.h3ccs-scene-head {
  display: flex; align-items: center; justify-content: space-between; gap: 8px 14px; flex-wrap: wrap;
  padding-bottom: 8px; border-bottom: 1px solid var(--h3c-border-subtle);
}
.h3ccs-scene-title-wrap { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; min-width: 0; }
.h3ccs-scene-title { margin: 0; font-size: 14px; font-weight: 650; color: var(--h3c-text-strong); }
.h3ccs-scene-meta { font-size: 12px; color: var(--h3c-text-muted); font-variant-numeric: tabular-nums; }

.h3ccs-scene-layout { display: flex; flex-direction: column; gap: 10px; min-width: 0; }
.h3ccs-scene-layout.is-pinned {
  display: grid; grid-template-columns: 248px minmax(0, 1fr); align-items: start; gap: 14px;
}
.h3ccs-root-rail {
  position: sticky; top: 6px;
  display: flex; flex-direction: column; gap: 8px;
  padding: 10px; border: 1px solid var(--h3b-pressed-line); border-radius: 8px;
  background: var(--h3c-accent-surface);
  box-shadow: var(--h3c-shadow-popover);
}
.h3ccs-root-rail-head {
  display: flex; flex-direction: column; gap: 2px;
  padding-bottom: 6px; border-bottom: 1px solid var(--h3c-border);
}
.h3ccs-root-rail-kicker {
  font-size: 11px; font-weight: 700; letter-spacing: 0.05em; text-transform: uppercase; color: var(--h3c-accent-muted);
}
.h3ccs-root-rail-title { font-size: 12px; font-weight: 600; color: var(--h3c-text-strong); }
.h3ccs-root-rail-tc {
  font: 500 11px/1.25 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  color: var(--h3c-text-muted); font-variant-numeric: tabular-nums;
}
.h3ccs-root-rail-frames { display: flex; flex-direction: column; gap: 7px; }

.h3ccs-clip-list { display: flex; flex-direction: column; gap: 10px; min-width: 0; }
.h3ccs-card {
  position: relative;
  overflow: hidden;
  display: flex; flex-direction: column; gap: 9px;
  padding: 11px 12px; border: 1px solid var(--h3c-border); border-radius: 8px; background: var(--h3c-surface-card);
}
.h3ccs-card[data-clip-color] { padding-top: 13px; }
.h3ccs-card[data-clip-color]::before {
  content: "";
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  height: 3px;
  background: var(--h3c-clip-color);
  pointer-events: none;
}
.h3ccs-card.is-selected { border-color: var(--h3c-state-active-border); box-shadow: inset 0 0 0 1px var(--h3b-pressed-line); }
.h3ccs-card.is-flagged { border-color: var(--h3c-danger-surface-border); background: var(--h3c-surface); }
.h3ccs-card-top {
  display: flex; align-items: center; justify-content: space-between; gap: 8px 12px; flex-wrap: wrap;
}
.h3ccs-card-id { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; min-width: 0; }
.h3ccs-clip-num { font-size: 13px; font-weight: 700; color: var(--h3c-text-strong); }
.h3ccs-timecode {
  font: 500 11px/1.25 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-variant-numeric: tabular-nums;
  padding: 2px 7px; border-radius: 4px; background: var(--h3c-surface-recessed); border: 1px solid var(--h3c-border); color: var(--h3c-text);
}
.h3ccs-card-actions { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; margin-left: auto; }

.h3ccs-badge {
  display: inline-flex; align-items: center; padding: 1px 7px; border-radius: 999px;
  font-size: 11px; font-weight: 550; line-height: 1.35; white-space: nowrap;
  border: 1px solid var(--h3c-border-strong); background: var(--h3c-surface-elevated); color: var(--h3c-text);
}
.h3ccs-badge-join-continue { border-color: var(--h3c-success-border); background: var(--h3c-success-surface); color: var(--h3c-success-text); }
.h3ccs-badge-join-cut { border-color: var(--h3c-warning-border); background: var(--h3c-warning-surface); color: var(--h3c-warning-text); }
.h3ccs-badge-join-bridge { border-color: var(--h3b-pressed-line); background: var(--h3c-accent-surface); color: var(--h3c-accent-text); }
.h3ccs-badge-join-new_scene { border-color: var(--h3c-purple-border); background: var(--h3c-purple-surface); color: var(--h3c-purple-text); }
.h3ccs-badge-memory { border-color: var(--h3b-pressed-line); background: var(--h3c-accent-surface); color: var(--h3c-accent-text); }
.h3ccs-badge-root { border-color: var(--h3b-accent-line); background: var(--h3b-pressed); color: var(--h3c-accent-text); }
.h3ccs-badge-ok { border-color: var(--h3c-success-border); background: var(--h3c-success-surface); color: var(--h3c-success-text); }
.h3ccs-badge-warn { border-color: var(--h3c-warning-border); background: var(--h3c-warning-surface); color: var(--h3c-warning-text); }
.h3ccs-badge-danger { border-color: var(--h3c-danger-surface-border); background: var(--h3c-danger-surface); color: var(--h3c-danger-text); }

.h3ccs-frames-row {
  display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; align-items: stretch;
}
.h3ccs-frames-row.has-drift-strip {
  grid-template-columns: minmax(170px, 0.95fr) repeat(2, minmax(0, 1fr));
}
.h3ccs-drift-strip {
  display: flex; flex-direction: column; gap: 5px;
  padding: 6px 7px; border: 1px dashed var(--h3b-pressed-line); border-radius: var(--h3c-control-radius); background: var(--h3c-accent-surface);
}
.h3ccs-drift-strip-label {
  font-size: 11px; font-weight: 650; letter-spacing: 0.03em; text-transform: uppercase; color: var(--h3c-accent-muted);
}
.h3ccs-drift-strip-pair { display: grid; grid-template-columns: 1fr 1fr; gap: 5px; }

.h3ccs-thumb-box {
  display: flex; flex-direction: column; gap: 4px; min-width: 0;
}
.h3ccs-thumb-caption {
  display: flex; align-items: center; justify-content: space-between; gap: 6px;
  font-size: 11px; color: var(--h3c-text-muted);
}
.h3ccs-thumb-stage {
  position: relative; width: 100%; aspect-ratio: 16 / 9;
  border: 1px solid var(--h3c-border); border-radius: var(--h3c-control-radius); overflow: hidden;
  background: var(--h3c-media-backdrop); display: flex; align-items: center; justify-content: center;
}
.h3ccs-thumb-img {
  display: block; width: 100%; height: 100%; object-fit: contain; background: var(--h3c-media-backdrop);
}
.h3ccs-thumb-fallback {
  display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 3px;
  width: 100%; height: 100%; padding: 8px; text-align: center;
  color: var(--h3c-text-muted); font-size: 11px; background: repeating-linear-gradient(
    -45deg, var(--h3c-surface-recessed), var(--h3c-surface-recessed) 8px, var(--h3c-surface-low) 8px, var(--h3c-surface-low) 16px
  );
}

.h3ccs-meta-row {
  display: flex; align-items: center; gap: 6px; flex-wrap: wrap; min-width: 0;
}
.h3ccs-cast-pill {
  display: inline-flex; align-items: center; gap: 4px;
  padding: 1px 7px; border-radius: 5px;
  border: 1px solid var(--h3c-border-strong); background: var(--h3c-surface-low); color: var(--h3c-text); font-size: 11px;
}
.h3ccs-cast-pill.is-place { border-color: var(--h3b-accent); background: var(--h3c-accent-surface); color: var(--h3c-accent-text); }
.h3ccs-cast-empty { font-size: 11px; color: var(--h3c-text-subtle); }

.h3ccs-prompt {
  margin: 0; padding: 6px 8px; border-radius: 5px;
  background: var(--h3c-surface-recessed); border: 1px solid var(--h3c-border-subtle);
  color: var(--h3c-text); font-size: 12px; line-height: 1.4; overflow-wrap: anywhere;
}
.h3ccs-prompt.is-empty { color: var(--h3c-text-subtle); font-style: italic; }

.h3ccs-telemetry {
  display: flex; flex-direction: column; gap: 5px;
  padding: 7px 9px; border-radius: var(--h3c-control-radius); background: var(--h3c-surface-recessed); border: 1px solid var(--h3c-border-subtle);
}
.h3ccs-metrics { display: flex; align-items: center; gap: 6px 10px; flex-wrap: wrap; font-size: 11px; }
.h3ccs-metric {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-variant-numeric: tabular-nums;
  padding: 1px 6px; border-radius: 4px; background: var(--h3c-surface); border: 1px solid var(--h3c-border); color: var(--h3c-text);
}
.h3ccs-metric.is-flagged { border-color: var(--h3c-danger-surface-border); background: var(--h3c-danger-surface); color: var(--h3c-danger-text); }
.h3ccs-warnings {
  display: flex; flex-direction: column; gap: 2px; margin: 0; padding: 0; list-style: none;
  font-size: 12px; color: var(--h3c-warning-text);
}
.h3ccs-warnings li { overflow-wrap: anywhere; }

/* Identity Consistency Matrix section */
.h3ccs-matrix-wrap {
  display: flex; flex-direction: column; gap: 14px; min-width: 0;
}
.h3ccs-matrix-head {
  display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  padding: 10px 12px; border: 1px solid var(--h3c-border); border-radius: 8px; background: var(--h3c-surface-low);
}
.h3ccs-matrix-kpis {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 8px;
}
.h3ccs-matrix-kpi {
  display: flex; flex-direction: column; gap: 2px;
  padding: 8px 10px; border: 1px solid var(--h3c-border); border-radius: 8px; background: var(--h3c-surface-card);
}
.h3ccs-matrix-kpi-lbl {
  font-size: 11px; text-transform: uppercase; letter-spacing: 0.04em; color: var(--h3c-text-muted);
}
.h3ccs-matrix-kpi-val {
  font-size: 14px; font-weight: 650; color: var(--h3c-text-strong); font-variant-numeric: tabular-nums;
}
.h3ccs-matrix-kpi-val.is-warn { color: var(--h3c-warning-text); }
.h3ccs-matrix-kpi-val.is-ok { color: var(--h3c-success-text); }
.h3ccs-matrix-cluster {
  display: flex; flex-direction: column; gap: 8px;
  padding: 11px 12px; border: 1px solid var(--h3c-border); border-radius: 8px; background: var(--h3c-surface-card);
}
.h3ccs-matrix-cluster.is-drifted { border-color: var(--h3c-warning-border); }
.h3ccs-matrix-table-wrap { width: 100%; overflow-x: auto; }
.h3ccs-matrix-table {
  width: 100%; border-collapse: collapse; font-size: 11.5px; font-variant-numeric: tabular-nums;
}
.h3ccs-matrix-table th, .h3ccs-matrix-table td {
  padding: 5px 8px; border-bottom: 1px solid var(--h3c-border-subtle); text-align: left; white-space: nowrap;
}
.h3ccs-matrix-table th { color: var(--h3c-text-muted); font-weight: 600; background: var(--h3c-surface-low); }
.h3ccs-matrix-table tr.is-onset td { background: var(--h3c-warning-surface); color: var(--h3c-warning-text); }
.h3ccs-matrix-recs { display: flex; flex-direction: column; gap: 8px; }
.h3ccs-matrix-rec {
  display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  padding: 9px 11px; border: 1px solid var(--h3b-pressed-line); border-radius: 8px; background: var(--h3c-accent-surface);
}
.h3ccs-matrix-rec-main { display: flex; flex-direction: column; gap: 3px; min-width: 0; flex: 1 1 260px; }
.h3ccs-matrix-rec-title { font-size: 12.5px; font-weight: 600; color: var(--h3c-text-strong); }
.h3ccs-matrix-rec-meta { font-size: 11.5px; color: var(--h3c-text-muted); }

@media (max-width: 820px) {
  .h3ccs-scene-layout.is-pinned { grid-template-columns: minmax(0, 1fr); }
  .h3ccs-root-rail { position: static; }
  .h3ccs-frames-row, .h3ccs-frames-row.has-drift-strip { grid-template-columns: minmax(0, 1fr); }
}
`;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

export function injectContinuitySheetStyle() {
  ensureThemeStyle();
  if (typeof document === 'undefined' || !document.head) return;
  if (document.getElementById?.(STYLE_ID)) return;
  const style = el('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

export function escapeHtml(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

export function sanitizeReportImageSrc(src) {
  const raw = String(src ?? '').trim();
  if (!raw) return '';
  if (/^data:image\/(?:png|jpeg|jpg|webp|gif|avif);base64,[a-z0-9+/=\s]+$/i.test(raw)) {
    return raw.replace(/\s+/g, '');
  }
  if (/^(?:https?:|blob:)/i.test(raw)) return raw;
  if ((raw.startsWith('/') && !raw.startsWith('//')) || raw.startsWith('./') || raw.startsWith('../')) {
    return raw;
  }
  return '';
}

export function formatSequenceTimecode(frame, fps = model.FPS) {
  const rate = Number.isFinite(fps) && fps > 0 ? Math.round(fps) : model.FPS;
  const total = Math.max(0, Math.round(Number(frame) || 0));
  const ff = total % rate;
  const totalSeconds = Math.floor(total / rate);
  const ss = totalSeconds % 60;
  const mm = Math.floor(totalSeconds / 60) % 60;
  const hh = Math.floor(totalSeconds / 3600);
  const pad = (n) => String(n).padStart(2, '0');
  return `${pad(hh)}:${pad(mm)}:${pad(ss)}:${pad(ff)}`;
}

function defaultViewUrl(file) {
  if (!file) return '';
  if (typeof file === 'string') return file;
  if (!file.filename) return '';
  const params = new URLSearchParams();
  params.set('filename', String(file.filename));
  if (file.subfolder) params.set('subfolder', String(file.subfolder));
  params.set('type', String(file.type || 'output'));
  if (file.v != null && file.v !== '') params.set('v', String(file.v));
  return `/view?${params.toString()}`;
}

function resolveThumbUrl(file, viewUrl) {
  if (!file) return '';
  if (typeof file === 'string') return file;
  if (typeof viewUrl === 'function') {
    try {
      const resolved = viewUrl(file);
      if (resolved) return String(resolved);
    } catch {
      // Fall back to standard ComfyUI /view query format.
    }
  }
  return defaultViewUrl(file);
}

function isNewSceneClip(state, index, box) {
  if (index === 0) return true;
  if (!box?.new_scene) return false;
  return box.cut !== false;
}

function summarizeClipPrompt(box) {
  const raw = typeof box?.prompt === 'string' && box.prompt.trim()
    ? box.prompt.trim()
    : (box?.prompt_spec && typeof box.prompt_spec === 'object'
      ? model.compilePromptSpec(box.prompt_spec).trim()
      : '');
  if (!raw) return { summary: '', shotCount: 0 };

  const hasStructMarkers = raw.includes(':') || raw.includes('[');
  const parsedShots = hasStructMarkers ? promptShots(raw) : null;
  const parsedSections = parsedShots?.sections ?? null;
  const shotFields = parsedShots?.shots ?? [];
  const shotCount = shotFields.length || (Array.isArray(box?.prompt_spec?.shots) ? box.prompt_spec.shots.length : 1);

  let candidate = '';
  if (shotFields.length) {
    candidate = shotFields
      .map((fieldItem) => {
        const cleanVal = String(fieldItem.value ?? '').replace(/\s+/g, ' ').trim();
        return cleanVal ? `${fieldItem.label} ${cleanVal}` : '';
      })
      .filter(Boolean)
      .join(' · ');
  }
  if (!candidate && parsedSections) {
    const summarySec = parsedSections.find((sec) => sec.key === 'summary');
    candidate = summarySec?.fields?.map((f) => f.value).join(' ').replace(/\s+/g, ' ').trim() ?? '';
  }
  if (!candidate) {
    candidate = raw.replace(/\s+/g, ' ').trim();
  }
  if (candidate.length > 220) {
    candidate = `${candidate.slice(0, 217).trimEnd()}…`;
  }
  return { summary: candidate, shotCount };
}

function escapeRegExp(text) {
  return String(text).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function compileBibleEntityIndex(state) {
  const entities = Array.isArray(state?.bible?.entities) ? state.bible.entities : [];
  const byId = new Map();
  const entries = [];
  for (const entity of entities) {
    if (!entity || !entity.id) continue;
    byId.set(entity.id, entity);
    const names = [entity.name, ...(Array.isArray(entity.aliases) ? entity.aliases : [])]
      .map((n) => String(n ?? '').trim())
      .filter((n) => n.length >= 2);
    const matcher = names.length
      ? new RegExp(`\\b(?:${names.map(escapeRegExp).join('|')})\\b`, 'i')
      : null;
    entries.push({ entity, matcher });
  }
  return { byId, entries };
}

function resolveActiveCastPills(state, index, positionMap, entityIndex = null) {
  const box = state?.boxes?.[index];
  if (!box) return [];
  const compiled = entityIndex ?? compileBibleEntityIndex(state);
  const { byId, entries } = compiled;
  const pills = [];
  const seenIds = new Set();

  const addEntity = (entity, roleHint = null) => {
    if (!entity || !entity.id || seenIds.has(entity.id)) return;
    seenIds.add(entity.id);
    let lookIdx = 0;
    if (Array.isArray(entity.looks) && entity.looks.length) {
      try {
        lookIdx = model.lookAt?.(entity, state.boxes, index, positionMap) ?? 0;
      } catch {
        lookIdx = 0;
      }
    }
    const lookObj = lookIdx > 0 ? entity.looks?.[lookIdx - 1] : null;
    const lookLabel = lookObj?.name ? String(lookObj.name) : (lookIdx > 0 ? `Look ${lookIdx}` : '');
    pills.push({
      id: String(entity.id),
      name: String(entity.name || entity.id),
      kind: roleHint || String(entity.kind || 'character'),
      lookLabel,
    });
  };

  if (box.schedule?.place && byId.has(box.schedule.place)) {
    addEntity(byId.get(box.schedule.place), 'place');
  }
  for (const id of box.schedule?.entities ?? []) {
    if (byId.has(id)) addEntity(byId.get(id));
  }
  for (const id of Object.values(box.cast ?? {})) {
    if (byId.has(id)) addEntity(byId.get(id));
  }

  let mentionedSlots = new Set();
  try {
    const assembled = model.assemblePrompt ? model.assemblePrompt(state, index) : (box.prompt || '');
    for (const m of assembled.matchAll(/@(image\d+)\b/gi)) {
      mentionedSlots.add(m[1].toLowerCase());
    }
  } catch {
    for (const m of String(box.prompt ?? '').matchAll(/@(image\d+)\b/gi)) {
      mentionedSlots.add(m[1].toLowerCase());
    }
  }

  const promptText = !box.schedule ? String(box.prompt ?? '') : '';
  const hasMentionedSlots = mentionedSlots.size > 0;
  for (const { entity, matcher } of entries) {
    if (seenIds.has(entity.id)) continue;
    if (hasMentionedSlots) {
      let lookIdx = 0;
      if (Array.isArray(entity.looks) && entity.looks.length) {
        try {
          lookIdx = model.lookAt?.(entity, state.boxes, index, positionMap) ?? 0;
        } catch {
          lookIdx = 0;
        }
      }
      const pics = (lookIdx > 0 ? entity.looks?.[lookIdx - 1]?.pictures : entity.pictures) ?? [];
      if (pics.some((slot) => mentionedSlots.has(String(slot).toLowerCase()))) {
        addEntity(entity);
        continue;
      }
    }
    if (!box.schedule && matcher && matcher.test(promptText)) {
      addEntity(entity);
    }
  }

  if (Array.isArray(box.prompt_spec?.subjects)) {
    for (const subj of box.prompt_spec.subjects) {
      if (subj?.entity_id && byId.has(subj.entity_id)) {
        addEntity(byId.get(subj.entity_id));
      } else if (subj?.name && String(subj.name).trim()) {
        const label = String(subj.name).trim();
        const key = `subj:${label.toLowerCase()}`;
        if (!seenIds.has(key) && !pills.some((p) => p.name.toLowerCase() === label.toLowerCase())) {
          seenIds.add(key);
          pills.push({ id: key, name: label, kind: 'character', lookLabel: '' });
        }
      }
    }
  }

  return pills;
}

function parseLumaFromWarnings(warnings) {
  for (const w of warnings) {
    const m = /exposure jumped\s+([0-9]+(?:\.[0-9]+)?)\s*L\*\s*(brighter|darker)/i.exec(String(w));
    if (m) {
      const val = Number(m[1]);
      if (Number.isFinite(val)) return m[2].toLowerCase() === 'darker' ? -val : val;
    }
  }
  return null;
}

function resolveClipThumb(state, index, kind, boxStatus, { context, connectedImages, trackIndex, viewUrl, isRendered = false }) {
  const thumbFile = kind === 'first' ? boxStatus?.first_thumb : boxStatus?.thumb;
  const suffix = kind === 'first' ? '_first.png' : '_last.png';
  if (thumbFile) {
    const url = resolveThumbUrl(thumbFile, viewUrl);
    if (url) {
      return {
        url,
        file: thumbFile,
        kind: 'rendered',
        label: kind === 'first' ? `Incoming (${suffix})` : `Outgoing (${suffix})`,
        badge: kind === 'first' ? 'First' : 'Last',
        fallbackText: '',
      };
    }
  }
  let guide = null;
  try {
    guide = endpointGuide(state, index, context, kind, trackIndex);
  } catch {
    guide = null;
  }
  if (guide?.guide) {
    const url = resolveThumbUrl(guide.guide, viewUrl);
    if (url) {
      return {
        url,
        file: guide.guide,
        kind: 'guide',
        label: kind === 'first' ? 'Incoming (Guide still)' : 'Outgoing (Guide still)',
        badge: 'Guide still',
        fallbackText: '',
      };
    }
  }
  let ref = null;
  try {
    ref = endpointReference(state, index, kind, connectedImages, trackIndex);
  } catch {
    ref = null;
  }
  if (ref) {
    const url = ref.preview || resolveThumbUrl(ref.mediaFile, viewUrl);
    if (url) {
      return {
        url: String(url),
        file: ref.mediaFile ?? null,
        kind: 'reference',
        label: kind === 'first' ? `Incoming (@${ref.name})` : `Outgoing (@${ref.name})`,
        badge: `@${ref.name}`,
        fallbackText: '',
      };
    }
  }
  return {
    url: '',
    file: null,
    kind: isRendered ? 'missing_still' : 'unrendered',
    label: kind === 'first' ? `Incoming (${suffix})` : `Outgoing (${suffix})`,
    badge: isRendered ? 'No still' : 'Unrendered',
    fallbackText: isRendered
      ? (kind === 'first' ? 'No extracted boundary still (incoming)' : 'No extracted boundary still (outgoing)')
      : (kind === 'first' ? 'Unrendered incoming frame' : 'Unrendered outgoing frame'),
  };
}

export function buildContinuitySheetModel(editorOrInput, options = {}) {
  const isEditor = Boolean(editorOrInput && typeof editorOrInput.statusOf === 'function');
  const state = (isEditor ? editorOrInput.state : editorOrInput?.state) ?? { boxes: [] };
  const boxes = Array.isArray(state.boxes) ? state.boxes : [];
  const rootStatus = isEditor ? editorOrInput.status : (editorOrInput?.status ?? null);
  const stale = Boolean(isEditor ? editorOrInput.stale : editorOrInput?.stale);
  const fps = Number.isFinite(options.fps) && options.fps > 0 ? options.fps : model.FPS;
  const context = Number.isFinite(options.context)
    ? options.context
    : (isEditor ? (editorOrInput.host?.context?.() ?? 39) : (editorOrInput?.context ?? 39));
  const connectedImages = options.connectedImages
    ?? (isEditor ? (editorOrInput.host?.connected?.()?.images ?? []) : (editorOrInput?.connectedImages ?? []));
  const viewUrl = options.viewUrl
    ?? (isEditor ? ((f) => editorOrInput.host?.viewUrl?.(f) ?? defaultViewUrl(f)) : (editorOrInput?.viewUrl ?? defaultViewUrl));
  const selectedRaw = options.selectedIndex
    ?? (isEditor ? editorOrInput.selected : editorOrInput?.selectedIndex)
    ?? 0;
  const currentClipIndex = boxes.length
    ? Math.max(0, Math.min(boxes.length - 1, Number.isInteger(selectedRaw) ? selectedRaw : 0))
    : -1;

  const projectTitle = String(
    options.projectTitle
      ?? (isEditor ? editorOrInput.host?.project?.title ?? editorOrInput.host?.project?.name : null)
      ?? state?.story?.title
      ?? 'H3 Continuity Sequence',
  ).trim() || 'H3 Continuity Sequence';

  const statusBoxes = Array.isArray(rootStatus?.boxes) ? rootStatus.boxes : null;
  const statusBoxById = new Map();
  if (statusBoxes) {
    for (const entry of statusBoxes) {
      if (entry && entry.id && !statusBoxById.has(entry.id)) {
        statusBoxById.set(entry.id, entry);
      }
    }
  }
  const statusBridgeByBoxId = new Map();
  if (Array.isArray(rootStatus?.bridges)) {
    for (const entry of rootStatus.bridges) {
      if (entry && entry.box && !statusBridgeByBoxId.has(entry.box)) {
        statusBridgeByBoxId.set(entry.box, entry);
      }
    }
  }

  const statusOfBox = (box, idx) => {
    if (!box) return null;
    if (isEditor) {
      const found = editorOrInput.statusOf(box);
      if (found) return found;
    } else if (typeof editorOrInput?.statusOf === 'function') {
      const found = editorOrInput.statusOf(box);
      if (found) return found;
    }
    if (!statusBoxes) return null;
    return statusBoxById.get(box.id) ?? statusBoxes[idx] ?? null;
  };

  const bridgeStatusOfId = (boxId) => {
    if (!boxId) return null;
    if (isEditor && typeof editorOrInput.bridgeStatusOf === 'function') {
      const found = editorOrInput.bridgeStatusOf(boxId);
      if (found) return found;
    } else if (typeof editorOrInput?.bridgeStatusOf === 'function') {
      const found = editorOrInput.bridgeStatusOf(boxId);
      if (found) return found;
    }
    return statusBridgeByBoxId.get(boxId) ?? null;
  };

  const durationFn = (_item, idx, ti) => model.visibleFrames(state, idx, ti);
  const trackIndex = boxes.length ? tracks.buildIndex(state, durationFn) : null;
  const positionMap = new Map(boxes.map((b, i) => [b.id, i]));
  const numberOfBoxId = (id) => {
    const pos = positionMap.get(id);
    return pos === undefined ? null : pos + 1;
  };
  const entityIndex = compileBibleEntityIndex(state);
  const entityNames = new Map();
  for (const [id, entity] of entityIndex.byId) {
    entityNames.set(id, String(entity.name || id));
  }

  const activeBridgesByBefore = new Map();
  for (const br of state.bridges ?? []) {
    if (br && br.before && br.bypass !== true) {
      activeBridgesByBefore.set(br.before, br);
    }
  }

  const scenes = [];
  const allClips = [];
  let currentScene = null;

  for (let index = 0; index < boxes.length; index += 1) {
    const box = boxes[index];
    const startFrame = trackIndex ? tracks.startFrame(state, box.id, trackIndex) : 0;
    const visFrames = model.visibleFrames(state, index, trackIndex);
    const rendFrames = model.renderedFrames(state, index, trackIndex);
    const endFrame = startFrame + visFrames;
    const startTimecode = formatSequenceTimecode(startFrame, fps);
    const endTimecode = formatSequenceTimecode(endFrame, fps);
    const durationSeconds = (visFrames / fps).toFixed(2);

    const opensNewScene = isNewSceneClip(state, index, box) || !currentScene;
    if (opensNewScene) {
      const sceneNumber = scenes.length + 1;
      currentScene = {
        sceneNumber,
        title: `Scene ${sceneNumber}`,
        placeName: '',
        startFrame,
        endFrame,
        startTimecode,
        endTimecode,
        rootClip: null,
        clips: [],
        flaggedCount: 0,
      };
      scenes.push(currentScene);
    } else {
      currentScene.startFrame = Math.min(currentScene.startFrame, startFrame);
      currentScene.endFrame = Math.max(currentScene.endFrame, endFrame);
      currentScene.startTimecode = formatSequenceTimecode(currentScene.startFrame, fps);
      currentScene.endTimecode = formatSequenceTimecode(currentScene.endFrame, fps);
    }

    const boxStatus = statusOfBox(box, index);
    const renderStatus = boxStatus?.status ?? 'pending';
    const isRendered = Boolean(
      boxStatus
      && renderStatus !== 'missing'
      && (boxStatus.video || boxStatus.stack || boxStatus.first_thumb || boxStatus.thumb || renderStatus === 'done'),
    );

    const incomingThumb = resolveClipThumb(state, index, 'first', boxStatus, {
      context, connectedImages, trackIndex, viewUrl, isRendered,
    });
    const outgoingThumb = resolveClipThumb(state, index, 'last', boxStatus, {
      context, connectedImages, trackIndex, viewUrl, isRendered,
    });

    const fresh = model.isFresh(state, index, trackIndex);
    const activeBridge = activeBridgesByBefore.get(box.id) ?? null;
    const bridgeStatus = activeBridge ? bridgeStatusOfId(box.id) : null;

    let joinKind = 'continue';
    let joinLabel = 'Continue';
    let joinDetail = '';
    if (activeBridge) {
      joinKind = 'bridge';
      joinLabel = 'Bridge';
      const bMode = activeBridge.mode ?? 'insert';
      joinDetail = bMode === 'edit' ? '0s edit bridge' : `${bMode} bridge`;
    } else if (opensNewScene) {
      joinKind = 'new_scene';
      joinLabel = 'New scene';
      joinDetail = index === 0 ? 'Sequence opening scene' : 'Scene boundary reset';
    } else if (fresh) {
      joinKind = 'cut';
      joinLabel = 'Cut';
      joinDetail = 'Hard cut within current scene';
    } else {
      joinKind = 'continue';
      joinLabel = 'Continue';
      joinDetail = `Carries ${context}f overlap`;
    }

    const rawMemory = String(box.memory ?? 'off');
    const baseMemoryLabel = MEMORY_LABELS[rawMemory] ?? rawMemory;
    const carriedContext = !fresh;
    const memoryCount = rawMemory === 'selected' && Array.isArray(box.memories) && box.memories.length
      ? ` (${box.memories.length})`
      : '';
    const memoryLabel = carriedContext && rawMemory === 'off'
      ? 'Off · carried'
      : `${baseMemoryLabel}${memoryCount}`;

    const hasExplicitFirstAnchor = Boolean(
      box.first
      || incomingThumb.kind === 'guide'
      || incomingThumb.kind === 'reference',
    );
    const disconnectedJoin = Boolean(
      !opensNewScene
      && fresh
      && !activeBridge
      && rawMemory === 'off'
      && !hasExplicitFirstAnchor,
    );

    const castPills = resolveActiveCastPills(state, index, positionMap, entityIndex);
    const placePill = castPills.find((p) => p.kind === 'place');
    if (!currentScene.placeName && placePill) {
      currentScene.placeName = placePill.name;
      currentScene.title = `Scene ${currentScene.sceneNumber} · ${placePill.name}`;
    }

    const { summary: promptSummary, shotCount } = summarizeClipPrompt(box);

    // Continuity Health telemetry
    const check = !stale && boxStatus?.check && !boxStatus.check.stale ? boxStatus.check : null;
    const continuityWarnings = (check?.continuity?.warnings ?? [])
      .filter((w) => typeof w === 'string' && w.trim())
      .map((w) => w.trim());

    const rawDeltaL = check?.continuity?.adjacent_luma_step ?? check?.continuity?.delta_l ?? null;
    const deltaL = Number.isFinite(Number(rawDeltaL)) && rawDeltaL !== null
      ? Number(rawDeltaL)
      : parseLumaFromWarnings(continuityWarnings);
    const deltaLFlagged = deltaL !== null && Math.abs(deltaL) >= LIGHTNESS_THRESHOLD;
    const deltaLText = deltaL !== null
      ? `ΔL* ${deltaL > 0 ? '+' : ''}${deltaL.toFixed(1)}`
      : 'ΔL* —';

    const rawDeltaE = check?.drift?.delta_e ?? check?.continuity?.delta_e ?? null;
    const deltaE = Number.isFinite(Number(rawDeltaE)) && rawDeltaE !== null ? Number(rawDeltaE) : null;
    const driftWords = typeof check?.drift?.words === 'string' ? check.drift.words.trim() : '';
    const driftAnchorBoxId = check?.drift?.box ?? null;
    const driftAnchorClipNumber = driftAnchorBoxId ? numberOfBoxId(driftAnchorBoxId) : null;
    const driftFlagged = Boolean(
      driftWords
      || check?.drift?.flagged
      || (deltaE !== null && deltaE >= DELTA_E_THRESHOLD),
    );
    let driftText = 'ΔE / Drift —';
    if (deltaE !== null && driftWords) {
      driftText = `ΔE ${deltaE.toFixed(1)} · ${driftWords}`;
    } else if (deltaE !== null) {
      driftText = `ΔE ${deltaE.toFixed(1)}`;
    } else if (driftWords) {
      const anchorRef = driftAnchorClipNumber != null ? ` vs Clip ${driftAnchorClipNumber}` : '';
      driftText = `Drift: ${driftWords}${anchorRef}`;
    } else if (check) {
      driftText = currentScene.clips.length === 0 ? 'Scene root' : 'Drift clean';
    }

    const rawVignette = check?.continuity?.vignette ?? null;
    const vignette = Number.isFinite(Number(rawVignette)) && rawVignette !== null ? Number(rawVignette) : null;
    const rawVigStep = check?.continuity?.vignette_step ?? null;
    const vignetteStep = Number.isFinite(Number(rawVigStep)) && rawVigStep !== null ? Number(rawVigStep) : null;
    const vignetteFlagged = Boolean(
      (vignette !== null && vignette >= VIGNETTE_THRESHOLD)
      || (vignetteStep !== null && Math.abs(vignetteStep) >= VIGNETTE_STEP_THRESHOLD),
    );
    let vignetteText = 'Vignette —';
    if (vignette !== null) {
      const stepPart = vignetteStep !== null && Math.abs(vignetteStep) >= 0.01
        ? ` (${vignetteStep > 0 ? '+' : ''}${Math.round(vignetteStep * 100)}%)`
        : '';
      vignetteText = `Vignette ${Math.round(vignette * 100)}%${stepPart}`;
    }

    const seamWarnings = [];
    const seenSeam = new Set();
    const pushSeam = (msg) => {
      const clean = String(msg ?? '').trim();
      if (clean && !seenSeam.has(clean)) {
        seenSeam.add(clean);
        seamWarnings.push(clean);
      }
    };
    if (!stale) {
      for (const w of boxStatus?.seam_warnings ?? []) {
        pushSeam(typeof w === 'string' ? w : w?.message);
      }
      for (const w of rootStatus?.seam_warnings ?? []) {
        if (w && (w.box === box.id || w.index === index + 1 || w.box_index === index)) {
          pushSeam(w.message);
        }
      }
    }

    const visionProblems = [];
    if (check?.error) visionProblems.push(String(check.error));
    for (const prob of check?.problems ?? []) {
      if (!prob?.what) continue;
      const about = prob.about === 'place' ? 'Place'
        : prob.about === 'join' ? 'Join'
        : prob.about === 'fx' ? 'Screen FX'
        : (entityNames.get(prob.about) ?? prob.about ?? 'QC');
      const shotSuffix = prob.shot > 0 ? ` (shot ${prob.shot})` : '';
      visionProblems.push(`${about}: ${String(prob.what).replace(/[.!?]?$/, `${shotSuffix}.`)}`);
    }

    const holdWarnings = [];
    for (const hold of check?.holds ?? []) {
      if (!hold) continue;
      const where = hold.join ? 'at the join' : `at ${((Number(hold.start_ms) || 0) / 1000).toFixed(1)} s`;
      holdWarnings.push(`Holds still: ${hold.frames} frames ${where}.`);
    }

    const timelineWarnings = [];
    if (disconnectedJoin) {
      timelineWarnings.push('Disconnected same-scene cut (Visual memory is Off without a bridge or First frame anchor).');
    }
    const carryErr = model.carryConflict(state, index, context, trackIndex);
    if (carryErr) timelineWarnings.push(carryErr);
    const dropErr = model.dropConflict(state, index, context, trackIndex);
    if (dropErr) timelineWarnings.push(dropErr);
    if (renderStatus === 'missing') {
      timelineWarnings.push(boxStatus?.reason || 'Rendered media file is missing on disk.');
    }
    if (activeBridge && (bridgeStatus?.status === 'problem' || bridgeStatus?.edge_stale)) {
      timelineWarnings.push(
        bridgeStatus.edge_stale
          ? 'Join Bridge edge is stale after an adjacent clip edit; re-render bridge.'
          : (bridgeStatus.note || 'Join Bridge has a configuration problem.'),
      );
    }

    const allWarnings = [];
    const seenAll = new Set();
    const pushWarn = (msg) => {
      const clean = String(msg ?? '').trim();
      if (clean && !seenAll.has(clean)) {
        seenAll.add(clean);
        allWarnings.push(clean);
      }
    };
    for (const list of [timelineWarnings, seamWarnings, continuityWarnings, visionProblems, holdWarnings]) {
      for (const item of list) pushWarn(item);
    }
    if (driftFlagged && driftWords) {
      const anchorLabel = driftAnchorClipNumber != null ? `Clip ${driftAnchorClipNumber}` : "the scene's root clip";
      pushWarn(`Drift: ${driftWords} compared to ${anchorLabel}.`);
    }

    const isFlagged = Boolean(
      allWarnings.length > 0
      || deltaLFlagged
      || driftFlagged
      || vignetteFlagged
      || renderStatus === 'outdated',
    );
    if (renderStatus === 'outdated' && !allWarnings.length) {
      pushWarn(boxStatus?.reason ? `Outdated render: ${boxStatus.reason}` : 'Outdated render: clip changed since last take.');
    }

    const isSceneRoot = currentScene.clips.length === 0;
    const color = model.clipColor(box);
    const colorName = color ? model.clipColorName(color) : '';
    const clipModel = {
      index,
      clipNumber: index + 1,
      id: String(box.id),
      color,
      colorName,
      sceneNumber: currentScene.sceneNumber,
      isSceneRoot,
      sceneRootClipNumber: isSceneRoot ? index + 1 : currentScene.rootClip.clipNumber,
      startFrame,
      endFrame,
      visibleFrames: visFrames,
      renderedFrames: rendFrames,
      startTimecode,
      endTimecode,
      durationSeconds,
      isSelected: index === currentClipIndex,
      renderStatus,
      isRendered,
      incomingThumb,
      outgoingThumb,
      join: {
        kind: joinKind,
        label: joinLabel,
        detail: joinDetail,
        disconnected: disconnectedJoin,
      },
      memory: {
        mode: rawMemory,
        label: memoryLabel,
        carriedContext,
      },
      castPills,
      promptSummary,
      shotCount,
      telemetry: {
        checked: Boolean(check),
        deltaL,
        deltaLFlagged,
        deltaLText,
        deltaE,
        driftWords,
        driftAnchorBoxId,
        driftAnchorClipNumber,
        driftFlagged,
        driftText,
        vignette,
        vignetteStep,
        vignetteFlagged,
        vignetteText,
        seamWarnings,
        continuityWarnings,
        visionProblems,
        holdWarnings,
        timelineWarnings,
        allWarnings,
      },
      isFlagged,
    };

    if (isSceneRoot) currentScene.rootClip = clipModel;
    if (isFlagged) currentScene.flaggedCount += 1;
    currentScene.clips.push(clipModel);
    allClips.push(clipModel);
  }

  const totalFrames = boxes.length
    ? (tracks.enabled(state)
      ? tracks.durationFrames(state, trackIndex)
      : model.totalFrames(state))
    : 0;
  const currentSceneNumber = currentClipIndex >= 0
    ? (allClips[currentClipIndex]?.sceneNumber ?? 1)
    : 1;

  const result = {
    projectTitle,
    fps,
    totalClips: allClips.length,
    totalScenes: scenes.length,
    totalFrames,
    totalTimecode: formatSequenceTimecode(totalFrames, fps),
    renderedCount: allClips.filter((c) => c.isRendered).length,
    flaggedCount: allClips.filter((c) => c.isFlagged).length,
    currentClipIndex,
    currentSceneNumber,
    scenes,
    clips: allClips,
  };
  Object.defineProperty(result, 'trackIndex', {
    value: trackIndex,
    enumerable: false,
    configurable: true,
  });
  return result;
}

export function filterContinuitySheetModel(sheetModel, { filter = 'all' } = {}) {
  const mode = FILTER_MODES.includes(filter) ? filter : 'all';
  const scenes = [];
  let shownClips = 0;

  for (const scene of sheetModel?.scenes ?? []) {
    if (mode === 'current_scene' && scene.sceneNumber !== sheetModel.currentSceneNumber) {
      continue;
    }
    const clips = mode === 'flagged'
      ? scene.clips.filter((clip) => clip.isFlagged)
      : scene.clips.slice();
    if (!clips.length) continue;
    shownClips += clips.length;
    scenes.push({
      ...scene,
      clips,
    });
  }

  return {
    ...sheetModel,
    filter: mode,
    shownClips,
    scenes,
  };
}

function renderReportThumbHtml(thumb, altLabel, imageMap = null) {
  const mapped = thumb?.url && imageMap?.has(thumb.url) ? imageMap.get(thumb.url) : thumb?.url;
  const safeSrc = sanitizeReportImageSrc(mapped);
  const safeCaption = escapeHtml(thumb?.label || altLabel);
  const safeBadge = escapeHtml(thumb?.badge || '');
  if (safeSrc) {
    return `<div class="rpt-thumb">`
      + `<div class="rpt-thumb-cap"><span>${safeCaption}</span><span class="rpt-thumb-tag">${safeBadge}</span></div>`
      + `<div class="rpt-thumb-frame"><img src="${escapeHtml(safeSrc)}" alt="${escapeHtml(altLabel)}"></div>`
      + `</div>`;
  }
  const fallback = escapeHtml(thumb?.fallbackText || 'Unrendered frame');
  return `<div class="rpt-thumb is-empty">`
    + `<div class="rpt-thumb-cap"><span>${safeCaption}</span><span class="rpt-thumb-tag">Unrendered</span></div>`
    + `<div class="rpt-thumb-frame"><div class="rpt-thumb-placeholder">${fallback}</div></div>`
    + `</div>`;
}

export function renderStoryboardReportHtml(sheetModel, {
  filter = 'all',
  pinSceneRoot = false,
  imageMap = null,
  generatedAt = null,
} = {}) {
  const view = filterContinuitySheetModel(sheetModel, { filter });
  const stamp = generatedAt || new Date().toISOString().replace('T', ' ').slice(0, 19);
  const filterTitle = view.filter === 'flagged'
    ? 'Flagged / Disconnected Joins Only'
    : view.filter === 'current_scene'
      ? `Current Scene Only (Scene ${view.currentSceneNumber})`
      : 'All Clips';

  const scenesHtml = view.scenes.map((scene) => {
    const root = scene.rootClip;
    const rootBannerHtml = pinSceneRoot && root
      ? `<div class="rpt-root-banner">`
        + `<div class="rpt-root-meta">`
        + `<div class="rpt-root-kicker">Pinned Scene Root Anchor</div>`
        + `<div class="rpt-root-title">Clip ${root.clipNumber} (${escapeHtml(root.startTimecode)} – ${escapeHtml(root.endTimecode)})</div>`
        + `</div>`
        + `<div class="rpt-root-thumbs">`
        + renderReportThumbHtml(root.incomingThumb, `Scene ${scene.sceneNumber} Root Clip ${root.clipNumber} incoming`, imageMap)
        + renderReportThumbHtml(root.outgoingThumb, `Scene ${scene.sceneNumber} Root Clip ${root.clipNumber} outgoing`, imageMap)
        + `</div>`
        + `</div>`
      : '';

    const clipsHtml = scene.clips.map((clip) => {
      const castHtml = clip.castPills.length
        ? clip.castPills.map((pill) => {
          const look = pill.lookLabel ? ` · ${pill.lookLabel}` : '';
          const cls = pill.kind === 'place' ? 'rpt-cast is-place' : 'rpt-cast';
          return `<span class="${cls}">${escapeHtml(pill.name + look)}</span>`;
        }).join('')
        : '<span class="rpt-muted">No cast scheduled</span>';

      const promptHtml = clip.promptSummary
        ? `<p class="rpt-prompt">${escapeHtml(clip.promptSummary)}</p>`
        : '<p class="rpt-prompt is-empty">No shot prompt written yet.</p>';

      const warningsHtml = clip.telemetry.allWarnings.length
        ? `<ul class="rpt-warnings">${clip.telemetry.allWarnings.map((w) => `<li>${escapeHtml(w)}</li>`).join('')}</ul>`
        : '';

      const rootCompareHtml = pinSceneRoot && root && !clip.isSceneRoot
        ? `<div class="rpt-root-inline">`
          + `<div class="rpt-root-inline-label">Vs Scene ${scene.sceneNumber} Root (Clip ${root.clipNumber})</div>`
          + `<div class="rpt-root-inline-grid">`
          + renderReportThumbHtml(root.incomingThumb, `Root Clip ${root.clipNumber} incoming`, imageMap)
          + renderReportThumbHtml(root.outgoingThumb, `Root Clip ${root.clipNumber} outgoing`, imageMap)
          + `</div>`
          + `</div>`
        : '';

      const safeColor = model.normalizeClipColor(clip.color);
      const safeColorName = safeColor ? (clip.colorName || model.clipColorName(safeColor)) : '';
      const colorAttrs = safeColor
        ? ` data-clip-color="${escapeHtml(safeColor)}" data-clip-color-name="${escapeHtml(safeColorName)}" style="--h3c-clip-color:${escapeHtml(safeColor)}"`
        : '';

      return `<article class="rpt-clip${clip.isFlagged ? ' is-flagged' : ''}" data-clip-id="${escapeHtml(clip.id)}"${colorAttrs}>`
        + `<header class="rpt-clip-head">`
        + `<div class="rpt-clip-title">`
        + `<strong>Clip ${clip.clipNumber}</strong>`
        + `<span class="rpt-tc">${escapeHtml(clip.startTimecode)} – ${escapeHtml(clip.endTimecode)} (${escapeHtml(clip.durationSeconds)}s · ${clip.visibleFrames}f)</span>`
        + `<span class="rpt-badge rpt-join-${escapeHtml(clip.join.kind)}">${escapeHtml(clip.join.label)}</span>`
        + `<span class="rpt-badge">Memory: ${escapeHtml(clip.memory.label)}</span>`
        + (clip.isSceneRoot ? '<span class="rpt-badge rpt-root-tag">Scene Root</span>' : '')
        + `</div>`
        + `<div class="rpt-clip-health">`
        + `<span class="rpt-badge ${clip.isFlagged ? 'is-warn' : 'is-ok'}">${clip.isFlagged ? 'Flagged' : 'Clean'}</span>`
        + `<span class="rpt-badge">${escapeHtml(clip.renderStatus)}</span>`
        + `</div>`
        + `</header>`
        + `<div class="rpt-frames${rootCompareHtml ? ' has-root-compare' : ''}">`
        + rootCompareHtml
        + renderReportThumbHtml(clip.incomingThumb, `Clip ${clip.clipNumber} incoming frame`, imageMap)
        + renderReportThumbHtml(clip.outgoingThumb, `Clip ${clip.clipNumber} outgoing frame`, imageMap)
        + `</div>`
        + `<div class="rpt-cast-row">${castHtml}</div>`
        + promptHtml
        + `<div class="rpt-telemetry">`
        + `<span class="rpt-metric${clip.telemetry.deltaLFlagged ? ' is-flagged' : ''}">${escapeHtml(clip.telemetry.deltaLText)}</span>`
        + `<span class="rpt-metric${clip.telemetry.driftFlagged ? ' is-flagged' : ''}">${escapeHtml(clip.telemetry.driftText)}</span>`
        + `<span class="rpt-metric${clip.telemetry.vignetteFlagged ? ' is-flagged' : ''}">${escapeHtml(clip.telemetry.vignetteText)}</span>`
        + `<span class="rpt-metric">Shots: ${clip.shotCount || 1}</span>`
        + `</div>`
        + warningsHtml
        + `</article>`;
    }).join('\n');

    return `<section class="rpt-scene" data-scene="${scene.sceneNumber}">`
      + `<header class="rpt-scene-head">`
      + `<h2>${escapeHtml(scene.title)}</h2>`
      + `<span>${escapeHtml(scene.startTimecode)} – ${escapeHtml(scene.endTimecode)} · ${scene.clips.length} clip${scene.clips.length === 1 ? '' : 's'}</span>`
      + `</header>`
      + rootBannerHtml
      + `<div class="rpt-scene-clips">${clipsHtml}</div>`
      + `</section>`;
  }).join('\n');

  const emptyHtml = view.scenes.length
    ? ''
    : '<div class="rpt-empty">No clips match the selected continuity report filter.</div>';

  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${escapeHtml(view.projectTitle)} — Storyboard &amp; Continuity Report</title>
<style>
  :root { color-scheme: dark light; }
  * { box-sizing: border-box; }
  body {
    margin: 0; padding: 24px;
    background: #12151d; color: #e5eaf3;
    font: 13px/1.45 system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  }
  .rpt-header {
    display: flex; flex-wrap: wrap; justify-content: space-between; gap: 12px;
    padding-bottom: 14px; margin-bottom: 20px; border-bottom: 2px solid #2b3344;
  }
  .rpt-header h1 { margin: 0 0 4px; font-size: 20px; }
  .rpt-summary { color: #9da8bc; font-size: 12px; font-variant-numeric: tabular-nums; }
  .rpt-scene {
    margin-bottom: 22px; padding: 14px;
    border: 1px solid #2a3242; border-radius: 8px; background: #171b24;
  }
  .rpt-scene-head {
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: baseline; gap: 8px;
    padding-bottom: 8px; margin-bottom: 12px; border-bottom: 1px solid #262e3d;
  }
  .rpt-scene-head h2 { margin: 0; font-size: 15px; }
  .rpt-root-banner {
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px;
    padding: 10px; margin-bottom: 12px; border: 1px solid #3f6098; border-radius: 7px; background: #131b2b;
  }
  .rpt-root-kicker { font-size: 10px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.06em; color: #87b4ff; }
  .rpt-root-thumbs { display: grid; grid-template-columns: repeat(2, 180px); gap: 8px; }
  .rpt-scene-clips { display: flex; flex-direction: column; gap: 12px; }
  .rpt-clip {
    position: relative;
    overflow: hidden;
    padding: 11px 12px; border: 1px solid #2c3445; border-radius: 7px; background: #1b202b;
    break-inside: avoid; page-break-inside: avoid;
  }
  .rpt-clip[data-clip-color] { box-shadow: inset 0 3px 0 0 var(--h3c-clip-color); padding-top: 13px; }
  .rpt-clip.is-flagged { border-color: #b45550; }
  .rpt-clip-head {
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px;
    margin-bottom: 8px;
  }
  .rpt-clip-title, .rpt-clip-health, .rpt-cast-row, .rpt-telemetry {
    display: flex; flex-wrap: wrap; align-items: center; gap: 6px;
  }
  .rpt-tc, .rpt-metric {
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size: 11px; font-variant-numeric: tabular-nums;
    padding: 2px 6px; border-radius: 4px; background: #121620; border: 1px solid #2b3344;
  }
  .rpt-metric.is-flagged { border-color: #c25b55; color: #ffb5b0; }
  .rpt-badge {
    font-size: 11px; padding: 1px 7px; border-radius: 999px;
    border: 1px solid #3c465c; background: #232a3a;
  }
  .rpt-badge.is-ok { border-color: #346b54; color: #9be3c0; }
  .rpt-badge.is-warn { border-color: #be5752; color: #ffb5b0; }
  .rpt-frames { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; margin-bottom: 8px; }
  .rpt-frames.has-root-compare { grid-template-columns: minmax(180px, 0.9fr) repeat(2, minmax(0, 1fr)); }
  .rpt-root-inline {
    padding: 6px; border: 1px dashed #45659c; border-radius: 6px; background: #141c2b;
  }
  .rpt-root-inline-label { font-size: 10px; font-weight: 700; text-transform: uppercase; color: #8ab6ff; margin-bottom: 4px; }
  .rpt-root-inline-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 5px; }
  .rpt-thumb-cap { display: flex; justify-content: space-between; font-size: 11px; color: #9ba6ba; margin-bottom: 3px; }
  .rpt-thumb-frame {
    aspect-ratio: 16 / 9; width: 100%; border: 1px solid #2c3344; border-radius: 5px;
    overflow: hidden; background: #0d1017; display: flex; align-items: center; justify-content: center;
  }
  .rpt-thumb-frame img { width: 100%; height: 100%; object-fit: contain; display: block; }
  .rpt-thumb-placeholder { padding: 8px; text-align: center; font-size: 11px; color: #7e889b; }
  .rpt-cast { font-size: 11px; padding: 1px 7px; border-radius: 4px; border: 1px solid #39455c; background: #151a24; }
  .rpt-cast.is-place { border-color: #3e6cb8; }
  .rpt-muted { font-size: 11px; color: #7e889b; }
  .rpt-prompt { margin: 7px 0; padding: 6px 8px; border-radius: 5px; background: #141821; border: 1px solid #252c3b; }
  .rpt-prompt.is-empty { color: #7e889b; font-style: italic; }
  .rpt-warnings { margin: 7px 0 0; padding-left: 18px; color: #f5b39b; font-size: 12px; }
  .rpt-empty { padding: 24px; text-align: center; border: 1px dashed #333c4e; border-radius: 8px; color: #9aa5b8; }

  @media print {
    @page { size: landscape; margin: 10mm; }
    body { padding: 0; background: #fff; color: #111827; font-size: 10.5pt; }
    .rpt-header { border-bottom-color: #cbd5e1; margin-bottom: 12px; }
    .rpt-summary, .rpt-thumb-cap, .rpt-muted { color: #475569; }
    .rpt-scene { background: #fff; border-color: #cbd5e1; break-inside: auto; margin-bottom: 14px; padding: 10px; }
    .rpt-scene-head { border-bottom-color: #e2e8f0; }
    .rpt-root-banner, .rpt-root-inline { background: #f8fafc; border-color: #94a3b8; }
    .rpt-root-kicker, .rpt-root-inline-label { color: #1d4ed8; }
    .rpt-clip { background: #fff; border-color: #cbd5e1; break-inside: avoid; page-break-inside: avoid; }
    .rpt-clip.is-flagged { border-color: #dc2626; }
    .rpt-tc, .rpt-metric, .rpt-badge, .rpt-cast, .rpt-prompt {
      background: #f8fafc; border-color: #cbd5e1; color: #0f172a;
    }
    .rpt-metric.is-flagged, .rpt-badge.is-warn { border-color: #dc2626; color: #991b1b; }
    .rpt-badge.is-ok { border-color: #15803d; color: #166534; }
    .rpt-thumb-frame { background: #f1f5f9; border-color: #cbd5e1; }
    .rpt-warnings { color: #991b1b; }
  }
</style>
</head>
<body>
  <header class="rpt-header">
    <div>
      <h1>${escapeHtml(view.projectTitle)} — Director Storyboard &amp; Continuity Report</h1>
      <div class="rpt-summary">
        ${view.shownClips} of ${view.totalClips} clips · ${view.totalScenes} scene${view.totalScenes === 1 ? '' : 's'}
        · Sequence runtime ${escapeHtml(view.totalTimecode)} @ ${view.fps} fps
        · ${view.renderedCount} rendered · ${view.flaggedCount} flagged
      </div>
    </div>
    <div class="rpt-summary">
      Filter: ${escapeHtml(filterTitle)}${pinSceneRoot ? ' · Pinned Scene Root Anchor' : ''}<br>
      Generated: ${escapeHtml(stamp)}
    </div>
  </header>
  ${scenesHtml}
  ${emptyHtml}
</body>
</html>`;
}

function bytesToBase64(bytes) {
  if (typeof Buffer !== 'undefined') {
    return Buffer.from(bytes).toString('base64');
  }
  let binary = '';
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

const DEFAULT_EXPORT_IMAGE_CONCURRENCY = 6;

function normalizeExportConcurrency(value, fallback = DEFAULT_EXPORT_IMAGE_CONCURRENCY) {
  const parsed = Number(value);
  if (!Number.isFinite(parsed) || parsed < 1) return fallback;
  return Math.floor(parsed);
}

async function resolveExportImageMap(sheetModel, {
  fetchImpl = globalThis.fetch,
  embedImages = true,
  origin = '',
  concurrency = DEFAULT_EXPORT_IMAGE_CONCURRENCY,
} = {}) {
  const urls = new Set();
  for (const clip of sheetModel?.clips ?? []) {
    if (clip.incomingThumb?.url) urls.add(clip.incomingThumb.url);
    if (clip.outgoingThumb?.url) urls.add(clip.outgoingThumb.url);
  }
  const baseOrigin = origin || (typeof globalThis.location?.origin === 'string' && globalThis.location.origin !== 'null'
    ? globalThis.location.origin
    : '');
  const map = new Map();
  const pending = [];

  for (const rawUrl of urls) {
    if (rawUrl.startsWith('data:image/')) {
      map.set(rawUrl, rawUrl);
      continue;
    }
    let resolvedUrl = rawUrl;
    if (baseOrigin && rawUrl.startsWith('/')) {
      resolvedUrl = `${baseOrigin}${rawUrl}`;
    }
    if (embedImages && typeof fetchImpl === 'function') {
      pending.push({ rawUrl, resolvedUrl });
    } else {
      map.set(rawUrl, resolvedUrl);
    }
  }

  const workerCount = Math.min(normalizeExportConcurrency(concurrency), pending.length);
  if (workerCount > 0) {
    let nextIndex = 0;
    const worker = async () => {
      while (nextIndex < pending.length) {
        const currentIndex = nextIndex;
        nextIndex += 1;
        const { rawUrl, resolvedUrl } = pending[currentIndex];
        let resolvedValue = resolvedUrl;
        try {
          const resp = await fetchImpl(resolvedUrl);
          if (resp?.ok && typeof resp.arrayBuffer === 'function') {
            const buf = new Uint8Array(await resp.arrayBuffer());
            const rawType = String(resp.headers?.get?.('content-type') || 'image/png').split(';')[0].trim().toLowerCase();
            const mime = /^image\/(?:png|jpeg|jpg|webp|gif|avif)$/.test(rawType) ? rawType : 'image/png';
            if (buf.byteLength > 0) {
              resolvedValue = `data:${mime};base64,${bytesToBase64(buf)}`;
            }
          }
        } catch {
          // Fall through cleanly to resolved URL when offline or running in unit tests without live HTTP.
        }
        map.set(rawUrl, resolvedValue);
      }
    };
    await Promise.all(Array.from({ length: workerCount }, () => worker()));
  }
  return map;
}

function reportFilename(projectTitle) {
  const slug = String(projectTitle ?? 'h3-sequence')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '') || 'h3-sequence';
  return `${slug}-storyboard-continuity-report.html`;
}

export async function exportStoryboardReportHtml(editorOrModel, {
  filter = 'all',
  pinSceneRoot = false,
  embedImages = true,
  fetchImpl = globalThis.fetch,
  download = true,
  generatedAt = null,
  concurrency = DEFAULT_EXPORT_IMAGE_CONCURRENCY,
} = {}) {
  const sheetModel = editorOrModel?.scenes && Array.isArray(editorOrModel.clips)
    ? editorOrModel
    : buildContinuitySheetModel(editorOrModel);
  const imageMap = await resolveExportImageMap(sheetModel, {
    fetchImpl,
    embedImages,
    concurrency: normalizeExportConcurrency(concurrency),
  });
  let embeddedCount = 0;
  for (const val of imageMap.values()) {
    if (String(val).startsWith('data:image/')) embeddedCount += 1;
  }
  const html = renderStoryboardReportHtml(sheetModel, {
    filter,
    pinSceneRoot,
    imageMap,
    generatedAt,
  });
  const filename = reportFilename(sheetModel.projectTitle);

  if (download && typeof document !== 'undefined') {
    const link = document.createElement('a');
    let objectUrl = '';
    if (typeof Blob === 'function' && typeof URL?.createObjectURL === 'function') {
      const blob = new Blob([html], { type: 'text/html;charset=utf-8' });
      objectUrl = URL.createObjectURL(blob);
      link.href = objectUrl;
    } else {
      link.href = `data:text/html;charset=utf-8,${encodeURIComponent(html)}`;
    }
    link.download = filename;
    link.rel = 'noopener';
    link.hidden = true;
    const host = document.body ?? document.head;
    host?.append?.(link);
    link.click?.();
    link.remove?.();
    if (objectUrl && typeof URL?.revokeObjectURL === 'function') {
      setTimeout(() => URL.revokeObjectURL(objectUrl), 0);
    }
  }

  return {
    html,
    filename,
    embeddedCount,
    clipCount: sheetModel.totalClips,
  };
}

function handleGlobalCaptureKeydown(event) {
  const sheet = activeOpenSheet;
  if (!sheet || !sheet.isOpen) return;

  if (event.key === 'Escape') {
    event.preventDefault?.();
    event.stopPropagation?.();
    event.stopImmediatePropagation?.();
    sheet.close({ restoreFocus: true });
    return;
  }

  const insideDialog = Boolean(sheet.dialog && event.target && sheet.dialog.contains?.(event.target));
  if (insideDialog) return;

  // When focus drops to document.body / documentElement or outside the modal, isolate Studio NLE shortcuts.
  const lower = String(event.key ?? '').toLowerCase();
  const hasCmd = Boolean(event.ctrlKey || event.metaKey);
  if (STUDIO_SHORTCUT_KEYS.has(lower) || (hasCmd && ['z', 'y', 'k'].includes(lower))) {
    event.preventDefault?.();
    event.stopPropagation?.();
    event.stopImmediatePropagation?.();
    sheet.dialog?.focus?.({ preventScroll: true });
  }
}

function attachCaptureGuards(extraTargets = []) {
  const attached = [];
  const seen = new Set();
  const candidates = [];
  if (typeof window !== 'undefined' && typeof window?.addEventListener === 'function') {
    candidates.push(window);
  }
  if (typeof document !== 'undefined' && typeof document?.addEventListener === 'function') {
    candidates.push(document);
  }
  for (const target of extraTargets) {
    if (target && typeof target.addEventListener === 'function') candidates.push(target);
  }
  for (const target of candidates) {
    if (seen.has(target)) continue;
    seen.add(target);
    target.addEventListener('keydown', handleGlobalCaptureKeydown, true);
    attached.push(target);
  }
  return attached;
}

function detachCaptureGuards(targets) {
  if (!Array.isArray(targets)) return;
  for (const target of targets) {
    target?.removeEventListener?.('keydown', handleGlobalCaptureKeydown, true);
  }
}

function buildThumbDom(thumb, altText, { compact = false } = {}) {
  const box = el('div', 'h3ccs-thumb-box');
  if (!compact) {
    const cap = el('div', 'h3ccs-thumb-caption');
    cap.append(el('span', '', thumb.label), el('span', '', thumb.badge));
    box.append(cap);
  }
  const stage = el('div', 'h3ccs-thumb-stage');
  const safeSrc = sanitizeReportImageSrc(thumb.url);
  if (safeSrc) {
    const img = el('img', 'h3ccs-thumb-img');
    img.src = safeSrc;
    img.alt = altText;
    img.draggable = false;
    img.addEventListener('error', () => {
      stage.replaceChildren(el('div', 'h3ccs-thumb-fallback', thumb.fallbackText || 'Frame unavailable'));
    });
    stage.append(img);
  } else {
    stage.append(el('div', 'h3ccs-thumb-fallback', thumb.fallbackText || 'Unrendered frame'));
  }
  box.append(stage);
  return box;
}

export class ContinuitySheetModal {
  constructor(editor, { fetchImpl = null } = {}) {
    this.editor = editor;
    this.fetchImpl = fetchImpl;
    this.isOpen = false;
    this.viewMode = 'sheet';
    this.filter = 'all';
    this.pinSceneRoot = false;
    this.exporting = false;
    this.opener = null;
    this.lastModel = null;
    this.identityMatrix = null;
    this.identityMatrixLoading = false;
    this.identityMatrixError = '';
    this._matrixLoadToken = 0;
    this._identityMatrixProjectKey = null;
    this.dialog = null;
    this._captureTargets = [];
    this._focusManager = null;
  }

  _currentProjectKey() {
    const host = this.editor?.host;
    const rawProjectId = typeof host?.projectId === 'function' ? host.projectId() : host?.projectId;
    const projectId = rawProjectId
      ?? host?.projectStore?.projectId
      ?? host?.existingProjectId?.()
      ?? host?.project?.id
      ?? '';
    const sequenceName = typeof host?.sequenceName === 'function'
      ? host.sequenceName()
      : (host?.sequenceName ?? host?.sequence ?? '');
    const projectName = host?.project?.name
      ?? (typeof host?.name === 'function' ? host.name() : host?.name)
      ?? this.editor?.state?.story?.title
      ?? '';
    return `${String(projectId ?? '')}::${String(sequenceName ?? '')}::${String(projectName ?? '')}`;
  }

  resetForProject() {
    this.close({ restoreFocus: false });
    this._matrixLoadToken += 1;
    this.identityMatrix = null;
    this.identityMatrixError = '';
    this.identityMatrixLoading = false;
    this._identityMatrixProjectKey = null;
    this.viewMode = 'sheet';
    if (this.matrixTabBtn) {
      this.matrixTabBtn.setAttribute('aria-pressed', 'false');
      this.matrixTabBtn.classList.remove('is-active');
    }
    for (const [key, btn] of this.filterButtons ?? []) {
      btn.setAttribute('aria-pressed', String(key === this.filter));
    }
  }

  _ensureDialog() {
    injectContinuitySheetStyle();
    if (this.dialog) return this.dialog;

    dialogSeq += 1;
    const titleId = `h3ccs-title-${dialogSeq}`;
    const dialog = el('dialog', 'h3c-dialog h3ccs-dialog');
    dialog.setAttribute('data-h3c-surface', '');
    dialog.tabIndex = -1;
    dialog.setAttribute('aria-modal', 'true');
    dialog.setAttribute('aria-labelledby', titleId);

    const head = el('header', 'h3ccs-head');
    const headMain = el('div', 'h3ccs-head-main');
    this.titleEl = el('h2', 'h3ccs-title', 'Continuity Contact Sheet & Storyboard');
    this.titleEl.id = titleId;
    this.subtitleEl = el('p', 'h3ccs-subtitle', '');
    headMain.append(this.titleEl, this.subtitleEl);

    const headActions = el('div', 'h3ccs-head-actions');
    this.exportBtn = el('button', 'h3ccs-btn h3ccs-btn-primary h3ccs-export-btn', 'Export Storyboard & Continuity Report (.html)');
    this.exportBtn.type = 'button';
    this.exportBtn.title = 'Download a self-contained, print-ready HTML/PDF Director Storyboard & Continuity Audit sheet';
    this.exportBtn.addEventListener('click', (event) => {
      event.preventDefault?.();
      event.stopPropagation?.();
      this.exportReport();
    });

    this.closeBtn = el('button', 'h3ccs-close', '×');
    this.closeBtn.type = 'button';
    this.closeBtn.title = 'Close continuity contact sheet (Esc)';
    this.closeBtn.setAttribute('aria-label', 'Close continuity contact sheet');
    this.closeBtn.addEventListener('click', (event) => {
      event.preventDefault?.();
      event.stopPropagation?.();
      this.close({ restoreFocus: true });
    });

    headActions.append(this.exportBtn, this.closeBtn);
    head.append(headMain, headActions);

    const toolbar = el('div', 'h3ccs-toolbar');
    const filtersGroup = el('div', 'h3ccs-filters');
    filtersGroup.setAttribute('role', 'group');
    filtersGroup.setAttribute('aria-label', 'Filter clips');

    this.filterButtons = new Map();
    const filterSpecs = [
      ['all', 'All Clips'],
      ['flagged', 'Flagged / Disconnected Joins Only'],
      ['current_scene', 'Current Scene Only'],
    ];
    for (const [mode, label] of filterSpecs) {
      const btn = el('button', 'h3ccs-pill h3ccs-filter-pill', label);
      btn.type = 'button';
      btn.dataset.filter = mode;
      btn.setAttribute('aria-pressed', String(this.filter === mode));
      btn.addEventListener('click', (event) => {
        event.preventDefault?.();
        event.stopPropagation?.();
        this.setFilter(mode);
      });
      this.filterButtons.set(mode, btn);
      filtersGroup.append(btn);
    }

    const toolbarRight = el('div', 'h3ccs-toolbar-right');
    this.matrixTabBtn = el('button', 'h3ccs-pill h3ccs-matrix-toggle', 'Identity Matrix');
    this.matrixTabBtn.type = 'button';
    this.matrixTabBtn.dataset.view = 'matrix';
    this.matrixTabBtn.title = CONTINUITY_SHEET_COPY.matrixTabTooltip;
    this.matrixTabBtn.setAttribute('aria-pressed', String(this.viewMode === 'matrix'));
    this.matrixTabBtn.addEventListener('click', (event) => {
      event.preventDefault?.();
      event.stopPropagation?.();
      this.setViewMode(this.viewMode === 'matrix' ? 'sheet' : 'matrix');
    });

    this.pinBtn = el('button', 'h3ccs-pill h3ccs-pin-toggle', 'Pin Scene Root Anchor');
    this.pinBtn.type = 'button';
    this.pinBtn.title = 'Pin each scene chapter’s canonical Root Clip incoming/outgoing frames beside every downstream clip to spot long-chain drift';
    this.pinBtn.setAttribute('aria-pressed', String(this.pinSceneRoot));
    this.pinBtn.addEventListener('click', (event) => {
      event.preventDefault?.();
      event.stopPropagation?.();
      this.setPinSceneRoot(!this.pinSceneRoot);
    });

    this.counterEl = el('span', 'h3ccs-counter', '');
    this.statusEl = el('span', 'h3ccs-status', '');
    this.statusEl.setAttribute('role', 'status');
    this.statusEl.hidden = true;
    toolbarRight.append(this.matrixTabBtn, this.pinBtn, this.counterEl, this.statusEl);
    toolbar.append(filtersGroup, toolbarRight);

    this.bodyEl = el('div', 'h3ccs-body');
    dialog.append(head, toolbar, this.bodyEl);

    dialog.addEventListener('click', (event) => {
      if (event.target === dialog) this.close({ restoreFocus: true });
    });
    dialog.addEventListener('cancel', (event) => {
      event.preventDefault?.();
      event.stopPropagation?.();
      this.close({ restoreFocus: true });
    });
    dialog.addEventListener('keydown', (event) => {
      if (!this.isOpen) return;
      if (event.key === 'Escape') {
        event.preventDefault?.();
        event.stopPropagation?.();
        event.stopImmediatePropagation?.();
        this.close({ restoreFocus: true });
        return;
      }
      if ((event.ctrlKey || event.metaKey) && ['z', 'y', 'k'].includes(String(event.key ?? '').toLowerCase())) {
        event.preventDefault?.();
      }
      // Prevent any keystroke inside the modal from bubbling into Studio's NLE timeline shortcuts.
      event.stopPropagation?.();
    });

    this.dialog = dialog;
    return dialog;
  }

  destroy() {
    this.close({ restoreFocus: false });
  }

  open(opener = null) {
    const dialog = this._ensureDialog();
    if (opener) this.opener = opener;

    if (activeOpenSheet && activeOpenSheet !== this) {
      activeOpenSheet.close({ restoreFocus: false });
    }
    activeOpenSheet = this;

    const studioRoot = this.editor?.root?.closest?.('.h3cx-studio') ?? null;
    detachCaptureGuards(this._captureTargets);
    this._captureTargets = attachCaptureGuards(studioRoot ? [studioRoot] : []);

    const mountTarget = (typeof document !== 'undefined' && document.body)
      ?? studioRoot
      ?? this.editor?.root
      ?? document.head;
    if (mountTarget && dialog.parentNode !== mountTarget) {
      mountTarget.append(dialog);
    }

    const projectKey = this._currentProjectKey();
    if (this._identityMatrixProjectKey !== null && this._identityMatrixProjectKey !== projectKey) {
      this._matrixLoadToken += 1;
      this.identityMatrix = null;
      this.identityMatrixError = '';
      this.identityMatrixLoading = false;
    }
    this._identityMatrixProjectKey = projectKey;

    this.isOpen = true;
    this._setStatus('');
    this.render();
    if (
      this.viewMode === 'matrix'
      && !this.identityMatrix
      && !this.identityMatrixError
      && !this.identityMatrixLoading
    ) {
      void this.loadIdentityMatrix();
    }

    if (typeof dialog.showModal === 'function') {
      try {
        if (!dialog.open) dialog.showModal();
      } catch {
        dialog.open = true;
      }
    } else {
      dialog.open = true;
    }
    dialog.setAttribute('open', '');
    if (!this._focusManager) {
      this._focusManager = createModalFocusManager({
        container: () => this.dialog,
        initialFocus: () => this.closeBtn,
        restoreFocus: false,
      });
    }
    this._focusManager.activate({ container: dialog, initialFocus: this.closeBtn, focus: false });
    this.closeBtn?.focus?.({ preventScroll: true });
    return dialog;
  }

  close({ restoreFocus = true } = {}) {
    const wasOpen = this.isOpen || Boolean(this.dialog?.open);
    this.isOpen = false;
    this._matrixLoadToken += 1;
    this.identityMatrixLoading = false;
    if (activeOpenSheet === this) activeOpenSheet = null;
    detachCaptureGuards(this._captureTargets);
    this._captureTargets = [];
    this._focusManager?.deactivate({ restoreFocus: false });

    if (this.dialog) {
      this.dialog.removeAttribute?.('open');
      if (typeof this.dialog.close === 'function') {
        try {
          if (this.dialog.open) this.dialog.close();
        } catch {
          this.dialog.open = false;
        }
      } else {
        this.dialog.open = false;
      }
      this.dialog.remove?.();
    }

    if (wasOpen && restoreFocus && this.opener && this.opener.isConnected !== false) {
      this.opener.focus?.({ preventScroll: true });
    }
  }

  setFilter(mode) {
    if (!FILTER_MODES.includes(mode)) return;
    this.filter = mode;
    this.viewMode = 'sheet';
    for (const [key, btn] of this.filterButtons ?? []) {
      btn.setAttribute('aria-pressed', String(key === mode));
    }
    if (this.matrixTabBtn) this.matrixTabBtn.setAttribute('aria-pressed', 'false');
    if (this.isOpen) this.render();
  }

  setViewMode(mode) {
    const next = mode === 'matrix' ? 'matrix' : 'sheet';
    this.viewMode = next;
    if (this.matrixTabBtn) {
      this.matrixTabBtn.setAttribute('aria-pressed', String(next === 'matrix'));
      this.matrixTabBtn.classList.toggle('is-active', next === 'matrix');
    }
    for (const [key, btn] of this.filterButtons ?? []) {
      btn.setAttribute('aria-pressed', String(next === 'sheet' && key === this.filter));
    }
    if (this.isOpen) this.render();
    if (next === 'matrix' && !this.identityMatrix && !this.identityMatrixLoading) {
      void this.loadIdentityMatrix();
    }
  }

  async loadIdentityMatrix({ fetchImpl = null } = {}) {
    const token = ++this._matrixLoadToken;
    const projectKey = this._currentProjectKey();
    this._identityMatrixProjectKey = projectKey;
    const isStale = () => token !== this._matrixLoadToken || this._currentProjectKey() !== projectKey;

    const fetcher = fetchImpl ?? this.fetchImpl ?? globalThis.fetch;
    const state = this.editor?.state ?? { boxes: [] };
    const name = this.editor?.host?.project?.name
      ?? this.editor?.host?.sequenceName?.()
      ?? this.editor?.host?.name?.()
      ?? '';
    this.identityMatrixLoading = true;
    this.identityMatrixError = '';
    if (this.isOpen && this.viewMode === 'matrix') this.render();

    if (typeof fetcher !== 'function') {
      if (isStale()) return null;
      this.identityMatrixLoading = false;
      this.identityMatrix = null;
      this.identityMatrixError = 'Identity consistency analysis requires a live Studio server connection.';
      if (this.isOpen && this.viewMode === 'matrix') this.render();
      return null;
    }

    try {
      const resp = await fetcher('/h3c/timeline/identity-matrix', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          timeline: state,
          name: String(name || ''),
          include_recommendations: true,
        }),
      });
      if (isStale()) return null;
      if (!resp || resp.status === 404 || resp.status === 405 || resp.status === 501) {
        this.identityMatrix = null;
        this.identityMatrixError = 'Identity Consistency Matrix endpoint is not available on this server yet.';
        return null;
      }
      let data = null;
      try {
        data = await resp.json();
      } catch {
        data = null;
      }
      if (isStale()) return null;
      if (!resp.ok || data?.ok === false) {
        this.identityMatrix = null;
        this.identityMatrixError = String(data?.error || data?.message || `Identity consistency analysis failed (HTTP ${resp.status}).`);
        return null;
      }
      this.identityMatrix = data?.report ?? data?.matrix ?? data ?? null;
      this.identityMatrixError = '';
      return this.identityMatrix;
    } catch {
      if (isStale()) return null;
      this.identityMatrix = null;
      this.identityMatrixError = 'Identity consistency analysis is currently unavailable (offline or endpoint not reachable).';
      return null;
    } finally {
      if (token !== this._matrixLoadToken) return;
      this.identityMatrixLoading = false;
      const currentKey = this._currentProjectKey();
      if (currentKey !== projectKey) {
        this.identityMatrix = null;
        this.identityMatrixError = '';
        this._identityMatrixProjectKey = currentKey;
      }
      if (this.isOpen && this.viewMode === 'matrix') this.render();
    }
  }

  applyIdentityAnchors(boxId, rawMemories) {
    const editor = this.editor;
    const boxes = editor?.state?.boxes;
    if (!Array.isArray(boxes) || !boxId) return false;
    if (isEditorReadOnly(editor)) {
      this._setStatus('Cannot pin anchors while timeline is read-only.', { error: true });
      return false;
    }
    const idx = boxes.findIndex((b) => b?.id === boxId);
    if (idx < 0) return false;
    const normalized = (Array.isArray(rawMemories) ? rawMemories : [])
      .map((item) => {
        const bId = String(item?.box ?? item?.box_id ?? '').trim();
        const frame = Number.isInteger(item?.frame) ? item.frame : Math.max(0, Math.round(Number(item?.frame) || 0));
        if (!bId) return null;
        return {
          box: bId,
          frame,
          label: String(item?.label || 'visual continuity').trim() || 'visual continuity',
        };
      })
      .filter(Boolean)
      .slice(0, 3);
    if (!normalized.length) return false;

    const summary = `Pinned ${normalized.length} visual memory anchor${normalized.length === 1 ? '' : 's'} to Clip ${idx + 1}`;
    const outcome = commitWithUndoToast(editor, () => {
      boxes[idx].memory = 'selected';
      boxes[idx].memories = normalized;
      return { count: normalized.length, clipNumber: idx + 1 };
    }, {
      onReadOnly: () => this._setStatus('Cannot pin anchors while timeline is read-only.', { error: true }),
      toast: () => summary,
    });
    if (!outcome.committed) return false;
    this._setStatus(`${summary} (Ctrl+Z to undo).`);
    return true;
  }

  setPinSceneRoot(enabled) {
    this.pinSceneRoot = Boolean(enabled);
    if (this.pinBtn) {
      this.pinBtn.setAttribute('aria-pressed', String(this.pinSceneRoot));
      this.pinBtn.classList.toggle('is-active', this.pinSceneRoot);
    }
    if (this.isOpen) this.render();
  }

  jumpToClip(clipIndex) {
    const boxes = this.editor?.state?.boxes;
    if (!Array.isArray(boxes) || clipIndex < 0 || clipIndex >= boxes.length) return false;
    const durationFn = (_item, idx) => model.visibleFrames(this.editor.state, idx);
    const startFrame = tracks.startFrame(this.editor.state, boxes[clipIndex].id, durationFn);

    this.close({ restoreFocus: false });

    if (typeof this.editor.select === 'function') {
      this.editor.select(clipIndex);
    } else if (typeof this.editor.selectClip === 'function') {
      this.editor.selectClip(clipIndex);
    } else {
      this.editor.selected = clipIndex;
    }

    this.editor.setPlayhead?.(startFrame);
    if (this.editor.expandedTimeline?.active) {
      this.editor.expandedTimeline.placePlayhead?.(startFrame);
    }

    const seekTarget = this.editor.rulerEl ?? this.editor.root;
    if (seekTarget && typeof seekTarget.dispatchEvent === 'function') {
      const seekEvent = typeof CustomEvent === 'function'
        ? new CustomEvent('h3c-seek', { bubbles: true, detail: { frame: startFrame } })
        : { type: 'h3c-seek', bubbles: true, detail: { frame: startFrame }, preventDefault() {}, stopPropagation() {} };
      seekTarget.dispatchEvent(seekEvent);
    }
    return true;
  }

  _setStatus(text, { error = false } = {}) {
    if (!this.statusEl) return;
    this.statusEl.textContent = text || '';
    this.statusEl.hidden = !text;
    this.statusEl.classList.toggle('is-error', Boolean(error));
  }

  async exportReport(options = {}) {
    if (this.exporting) return null;
    this._ensureDialog();
    this.exporting = true;
    // Shift focus to dialog BEFORE disabling exportBtn so activeElement never drops to document.body (#106).
    if (this.isOpen) this.dialog?.focus?.({ preventScroll: true });
    if (this.exportBtn) this.exportBtn.disabled = true;
    this._setStatus('Preparing storyboard report…');

    try {
      const sheetModel = this.lastModel ?? buildContinuitySheetModel(this.editor);
      const result = await exportStoryboardReportHtml(sheetModel, {
        filter: this.filter,
        pinSceneRoot: this.pinSceneRoot,
        ...options,
      });
      this._setStatus(`Exported ${result.filename}`);
      return result;
    } catch (err) {
      this._setStatus(err?.message || 'Failed to export report.', { error: true });
      return null;
    } finally {
      this.exporting = false;
      if (this.exportBtn) this.exportBtn.disabled = false;
      if (this.isOpen) this.exportBtn?.focus?.({ preventScroll: true });
    }
  }

  render() {
    this._ensureDialog();
    const sheetModel = buildContinuitySheetModel(this.editor);
    this.lastModel = sheetModel;
    const view = filterContinuitySheetModel(sheetModel, { filter: this.filter });

    this.subtitleEl.textContent = `${sheetModel.projectTitle} · ${sheetModel.totalClips} clip${sheetModel.totalClips === 1 ? '' : 's'} · ${sheetModel.totalScenes} scene${sheetModel.totalScenes === 1 ? '' : 's'} · ${sheetModel.totalTimecode} @ ${sheetModel.fps} fps · ${sheetModel.renderedCount} rendered · ${sheetModel.flaggedCount} flagged`;
    this.counterEl.textContent = `Showing ${view.shownClips} of ${sheetModel.totalClips} clips`;

    for (const [key, btn] of this.filterButtons) {
      btn.setAttribute('aria-pressed', String(this.viewMode === 'sheet' && key === this.filter));
    }
    if (this.matrixTabBtn) {
      this.matrixTabBtn.setAttribute('aria-pressed', String(this.viewMode === 'matrix'));
      this.matrixTabBtn.classList.toggle('is-active', this.viewMode === 'matrix');
    }
    this.pinBtn.setAttribute('aria-pressed', String(this.pinSceneRoot));
    this.pinBtn.classList.toggle('is-active', this.pinSceneRoot);
    this.pinBtn.hidden = this.viewMode === 'matrix';

    if (this.viewMode === 'matrix') {
      this.bodyEl.replaceChildren(this._renderIdentityMatrix(sheetModel));
      return view;
    }

    if (!view.scenes.length) {
      const emptyMsg = !sheetModel.totalClips
        ? 'No clips on the timeline yet.'
        : this.filter === 'flagged'
          ? 'No flagged clips or disconnected joins in this sequence.'
          : 'No clips in the current scene.';
      this.bodyEl.replaceChildren(el('div', 'h3ccs-empty', emptyMsg));
      return view;
    }

    const sceneNodes = view.scenes.map((scene) => this._renderScene(scene));
    this.bodyEl.replaceChildren(...sceneNodes);
    return view;
  }

  _renderScene(scene) {
    const section = el('section', 'h3ccs-scene');
    section.dataset.scene = String(scene.sceneNumber);

    const head = el('header', 'h3ccs-scene-head');
    const titleWrap = el('div', 'h3ccs-scene-title-wrap');
    titleWrap.append(el('h3', 'h3ccs-scene-title', scene.title));
    if (scene.flaggedCount > 0) {
      titleWrap.append(el('span', 'h3ccs-badge h3ccs-badge-danger', `${scene.flaggedCount} flagged`));
    } else {
      titleWrap.append(el('span', 'h3ccs-badge h3ccs-badge-ok', 'Continuity clean'));
    }
    const meta = el(
      'span',
      'h3ccs-scene-meta',
      `${scene.startTimecode} – ${scene.endTimecode} · ${scene.clips.length} clip${scene.clips.length === 1 ? '' : 's'}`,
    );
    head.append(titleWrap, meta);

    const layout = el('div', `h3ccs-scene-layout${this.pinSceneRoot ? ' is-pinned' : ''}`);
    if (this.pinSceneRoot && scene.rootClip) {
      layout.append(this._renderSceneRootRail(scene));
    }

    const list = el('div', 'h3ccs-clip-list');
    for (const clip of scene.clips) {
      list.append(this._renderClipCard(clip, scene.rootClip));
    }
    layout.append(list);

    section.append(head, layout);
    return section;
  }

  _renderSceneRootRail(scene) {
    const root = scene.rootClip;
    const rail = el('aside', 'h3ccs-root-rail');
    rail.dataset.rootClipId = root.id;
    rail.setAttribute('aria-label', `Pinned Scene ${scene.sceneNumber} Root Anchor Clip ${root.clipNumber}`);

    const head = el('div', 'h3ccs-root-rail-head');
    head.append(
      el('span', 'h3ccs-root-rail-kicker', `Scene ${scene.sceneNumber} Root Anchor`),
      el('span', 'h3ccs-root-rail-title', `Clip ${root.clipNumber}${scene.placeName ? ` · ${scene.placeName}` : ''}`),
      el('span', 'h3ccs-root-rail-tc', `${root.startTimecode} – ${root.endTimecode}`),
    );

    const frames = el('div', 'h3ccs-root-rail-frames');
    frames.append(
      buildThumbDom(root.incomingThumb, `Scene ${scene.sceneNumber} Root Clip ${root.clipNumber} incoming frame`),
      buildThumbDom(root.outgoingThumb, `Scene ${scene.sceneNumber} Root Clip ${root.clipNumber} outgoing frame`),
    );

    rail.append(head, frames);
    return rail;
  }

  _renderClipCard(clip, rootClip) {
    const card = el(
      'article',
      `h3ccs-card${clip.isSelected ? ' is-selected' : ''}${clip.isFlagged ? ' is-flagged' : ''}`,
    );
    card.dataset.boxId = clip.id;
    card.dataset.clipNumber = String(clip.clipNumber);
    const safeColor = model.normalizeClipColor(clip.color);
    if (safeColor) {
      card.dataset.clipColor = safeColor;
      card.dataset.clipColorName = clip.colorName || model.clipColorName(safeColor);
      if (typeof card.style?.setProperty === 'function') card.style.setProperty('--h3c-clip-color', safeColor);
      else card.style['--h3c-clip-color'] = safeColor;
    }

    const top = el('div', 'h3ccs-card-top');
    const idGroup = el('div', 'h3ccs-card-id');
    idGroup.append(
      el('span', 'h3ccs-clip-num', `Clip ${clip.clipNumber}`),
      el('span', 'h3ccs-timecode', `${clip.startTimecode} – ${clip.endTimecode} · ${clip.durationSeconds}s`),
    );

    const joinBadge = el('span', `h3ccs-badge h3ccs-badge-join-${clip.join.kind}`, clip.join.label);
    if (clip.join.detail) joinBadge.title = clip.join.detail;
    idGroup.append(joinBadge);

    const memBadge = el('span', 'h3ccs-badge h3ccs-badge-memory', `Memory: ${clip.memory.label}`);
    idGroup.append(memBadge);

    if (clip.isSceneRoot) {
      idGroup.append(el('span', 'h3ccs-badge h3ccs-badge-root', 'Scene Root'));
    }

    const actions = el('div', 'h3ccs-card-actions');
    const healthClass = clip.isFlagged ? 'h3ccs-badge-danger' : (clip.isRendered ? 'h3ccs-badge-ok' : 'h3ccs-badge-warn');
    const healthLabel = clip.isFlagged ? 'Flagged' : (clip.isRendered ? 'Clean' : 'Unrendered');
    actions.append(el('span', `h3ccs-badge ${healthClass}`, healthLabel));

    const jumpBtn = el('button', 'h3ccs-btn h3ccs-jump-btn', 'Jump to Clip');
    jumpBtn.type = 'button';
    jumpBtn.dataset.clipIndex = String(clip.index);
    jumpBtn.title = `Select Clip ${clip.clipNumber} and move playhead to ${clip.startTimecode}`;
    jumpBtn.addEventListener('click', (event) => {
      event.preventDefault?.();
      event.stopPropagation?.();
      this.jumpToClip(clip.index);
    });
    actions.append(jumpBtn);
    top.append(idGroup, actions);

    const showDriftStrip = Boolean(this.pinSceneRoot && rootClip && !clip.isSceneRoot);
    const framesRow = el('div', `h3ccs-frames-row${showDriftStrip ? ' has-drift-strip' : ''}`);
    if (showDriftStrip) {
      const strip = el('div', 'h3ccs-drift-strip');
      strip.dataset.anchorClipNumber = String(rootClip.clipNumber);
      strip.append(el('div', 'h3ccs-drift-strip-label', `Pinned Root · Clip ${rootClip.clipNumber}`));
      const pair = el('div', 'h3ccs-drift-strip-pair');
      pair.append(
        buildThumbDom(rootClip.incomingThumb, `Pinned Root Clip ${rootClip.clipNumber} incoming`, { compact: true }),
        buildThumbDom(rootClip.outgoingThumb, `Pinned Root Clip ${rootClip.clipNumber} outgoing`, { compact: true }),
      );
      strip.append(pair);
      framesRow.append(strip);
    }
    framesRow.append(
      buildThumbDom(clip.incomingThumb, `Clip ${clip.clipNumber} incoming frame`),
      buildThumbDom(clip.outgoingThumb, `Clip ${clip.clipNumber} outgoing frame`),
    );

    const castRow = el('div', 'h3ccs-meta-row');
    if (clip.castPills.length) {
      for (const pill of clip.castPills) {
        const text = pill.lookLabel ? `${pill.name} · ${pill.lookLabel}` : pill.name;
        const cls = pill.kind === 'place' ? 'h3ccs-cast-pill is-place' : 'h3ccs-cast-pill';
        castRow.append(el('span', cls, text));
      }
    } else {
      castRow.append(el('span', 'h3ccs-cast-empty', 'No active cast'));
    }

    const promptEl = clip.promptSummary
      ? el('p', 'h3ccs-prompt', clip.promptSummary)
      : el('p', 'h3ccs-prompt is-empty', 'No shot prompt written yet.');

    const telemetryEl = el('div', 'h3ccs-telemetry');
    const metricsRow = el('div', 'h3ccs-metrics');
    const dlMetric = el('span', `h3ccs-metric${clip.telemetry.deltaLFlagged ? ' is-flagged' : ''}`, clip.telemetry.deltaLText);
    const deMetric = el('span', `h3ccs-metric${clip.telemetry.driftFlagged ? ' is-flagged' : ''}`, clip.telemetry.driftText);
    const vigMetric = el('span', `h3ccs-metric${clip.telemetry.vignetteFlagged ? ' is-flagged' : ''}`, clip.telemetry.vignetteText);
    const seamCountText = `Seam warnings: ${clip.telemetry.seamWarnings.length}`;
    const seamMetric = el('span', `h3ccs-metric${clip.telemetry.seamWarnings.length ? ' is-flagged' : ''}`, seamCountText);
    metricsRow.append(dlMetric, deMetric, vigMetric, seamMetric);
    telemetryEl.append(metricsRow);

    if (clip.telemetry.allWarnings.length) {
      const warnList = el('ul', 'h3ccs-warnings');
      for (const warn of clip.telemetry.allWarnings) {
        warnList.append(el('li', '', warn));
      }
      telemetryEl.append(warnList);
    }

    card.append(top, framesRow, castRow, promptEl, telemetryEl);
    return card;
  }

  _renderIdentityMatrix(sheetModel) {
    const wrap = el('section', 'h3ccs-matrix-wrap');
    wrap.dataset.section = 'identity-matrix';

    const head = el('div', 'h3ccs-matrix-head');
    const headLeft = el('div', 'h3ccs-head-main');
    headLeft.append(
      el('h3', 'h3ccs-scene-title', 'Identity Consistency Matrix'),
      el('p', 'h3ccs-subtitle', CONTINUITY_SHEET_COPY.matrixSubtitle),
    );
    const refreshBtn = el('button', 'h3ccs-btn', this.identityMatrixLoading ? 'Analyzing…' : 'Refresh Matrix');
    refreshBtn.type = 'button';
    refreshBtn.dataset.action = 'refresh-identity-matrix';
    refreshBtn.disabled = this.identityMatrixLoading;
    refreshBtn.addEventListener('click', (event) => {
      event.preventDefault?.();
      event.stopPropagation?.();
      void this.loadIdentityMatrix();
    });
    head.append(headLeft, refreshBtn);
    wrap.append(head);

    if (this.identityMatrixLoading) {
      wrap.append(el('div', 'h3ccs-empty', 'Computing cast & location identity consistency matrix…'));
      return wrap;
    }
    if (this.identityMatrixError) {
      const errBox = el('div', 'h3ccs-empty h3ccs-empty-error');
      errBox.append(el('div', 'h3ccs-empty-msg', this.identityMatrixError));
      const retryBtn = el('button', 'h3ccs-btn', 'Retry');
      retryBtn.type = 'button';
      retryBtn.dataset.action = 'retry-identity-matrix';
      retryBtn.disabled = this.identityMatrixLoading;
      retryBtn.addEventListener('click', (event) => {
        event.preventDefault?.();
        event.stopPropagation?.();
        if (this.identityMatrixLoading) return;
        retryBtn.disabled = true;
        if (typeof document !== 'undefined' && document.activeElement === retryBtn) {
          this.dialog?.focus?.({ preventScroll: true });
        }
        void this.loadIdentityMatrix();
      });
      errBox.append(retryBtn);
      wrap.append(errBox);
      return wrap;
    }

    const data = this.identityMatrix;
    const castClusters = data?.cast_clusters && typeof data.cast_clusters === 'object'
      ? Object.values(data.cast_clusters)
      : [];
    const locationClusters = data?.location_clusters && typeof data.location_clusters === 'object'
      ? Object.values(data.location_clusters)
      : [];
    const sceneRuns = Array.isArray(data?.scene_runs) ? data.scene_runs : [];
    const clusters = [
      ...castClusters.map((c) => ({ ...c, _kindLabel: 'Cast' })),
      ...locationClusters.map((c) => ({ ...c, _kindLabel: 'Location' })),
      ...sceneRuns.map((c) => ({ ...c, _kindLabel: 'Scene' })),
    ];
    const alerts = Array.isArray(data?.alerts) ? data.alerts : [];
    const rawRecs = Array.isArray(data?.recommendations)
      ? data.recommendations
      : (data?.recommendations && typeof data.recommendations === 'object' ? Object.values(data.recommendations) : []);

    if (!data || (!clusters.length && !alerts.length && !rawRecs.length && !(Array.isArray(data.clips) && data.clips.length))) {
      wrap.append(el('div', 'h3ccs-empty', 'No identity consistency clusters available yet. Render at least two clips to inspect cast/location drift and anchor recommendations.'));
      return wrap;
    }

    const clipNumById = new Map((sheetModel?.clips ?? []).map((c) => [c.id, c.clipNumber]));
    const formatPct = (v) => (typeof v === 'number' && Number.isFinite(v) ? `${Math.round(v * 100)}%` : '—');
    const formatNum = (v) => (typeof v === 'number' && Number.isFinite(v) ? v.toFixed(2) : '—');

    const kpis = el('div', 'h3ccs-matrix-kpis');
    const drifted = Boolean(data.drifted || alerts.length > 0 || clusters.some((c) => c.drifted));
    const onsetIdx = Number.isInteger(data.drift_onset_index) ? data.drift_onset_index : null;
    const flaggedCount = Array.isArray(data.flagged_indices) ? data.flagged_indices.length : 0;

    const addKpi = (label, value, tone = '') => {
      const box = el('div', 'h3ccs-matrix-kpi');
      box.append(
        el('span', 'h3ccs-matrix-kpi-lbl', label),
        el('span', `h3ccs-matrix-kpi-val${tone ? ` ${tone}` : ''}`, value),
      );
      kpis.append(box);
    };
    addKpi('Sequence Identity', drifted ? 'Drift detected' : 'Consistent', drifted ? 'is-warn' : 'is-ok');
    addKpi(CONTINUITY_SHEET_COPY.driftOnsetKpiLabel, onsetIdx != null ? `Clip ${onsetIdx + 1}` : 'None', onsetIdx != null ? 'is-warn' : 'is-ok');
    addKpi('Flagged Clips', String(flaggedCount), flaggedCount > 0 ? 'is-warn' : 'is-ok');
    addKpi('Pin Recommendations', String(rawRecs.length));
    wrap.append(kpis);

    if (rawRecs.length) {
      const recSection = el('div', 'h3ccs-matrix-recs');
      recSection.append(el('h4', 'h3ccs-scene-title', '1-Click Visual Memory Anchor Recommendations'));
      const readOnly = Boolean(this.editor?.readOnly?.length || this.editor?.promptDraftsReady?.() === false);
      for (const rec of rawRecs) {
        const boxId = String(rec?.box_id ?? rec?.box ?? '').trim();
        const clipNum = Number.isInteger(rec?.box_index) ? rec.box_index + 1 : (clipNumById.get(boxId) ?? '?');
        const mems = Array.isArray(rec?.memories)
          ? rec.memories
          : (Array.isArray(rec?.anchors)
            ? rec.anchors.map((a) => ({ box: a.box_id ?? a.box, frame: a.frame, label: a.label || 'visual continuity' }))
            : []);
        if (!boxId || !mems.length) continue;

        const row = el('div', 'h3ccs-matrix-rec');
        row.dataset.boxId = boxId;
        const main = el('div', 'h3ccs-matrix-rec-main');
        const driftLabel = Array.isArray(rec.drift_kinds) && rec.drift_kinds.length
          ? ` · ${rec.drift_kinds.join(', ').replaceAll('_', ' ')}`
          : '';
        main.append(el('div', 'h3ccs-matrix-rec-title', `Clip ${clipNum}${driftLabel}`));
        const anchorSummary = mems
          .map((m) => {
            const srcNum = clipNumById.get(m.box) ?? m.box;
            return `Clip ${srcNum} @ f${m.frame}${m.label ? ` (${m.label})` : ''}`;
          })
          .join(' · ');
        main.append(el('div', 'h3ccs-matrix-rec-meta', `Pin anchors: ${anchorSummary}`));

        const pinAction = el('button', 'h3ccs-btn h3ccs-btn-primary', 'Pin Anchors');
        pinAction.type = 'button';
        pinAction.dataset.action = 'apply-identity-anchors';
        pinAction.dataset.boxId = boxId;
        pinAction.disabled = readOnly;
        if (readOnly) pinAction.title = 'Timeline is read-only';
        pinAction.addEventListener('click', (event) => {
          event.preventDefault?.();
          event.stopPropagation?.();
          if (this.applyIdentityAnchors(boxId, mems)) {
            pinAction.textContent = 'Pinned';
          }
        });
        row.append(main, pinAction);
        recSection.append(row);
      }
      wrap.append(recSection);
    }

    if (alerts.length) {
      const alertBox = el('div', 'h3ccs-telemetry');
      alertBox.append(el('span', 'h3ccs-scene-title', `Drift Alerts (${alerts.length})`));
      const ul = el('ul', 'h3ccs-warnings');
      for (const al of alerts) {
        const onsetTag = Number.isInteger(al.drift_onset_index) ? ` [onset Clip ${al.drift_onset_index + 1}]` : '';
        ul.append(el('li', '', `${al.cluster_id || al.cluster_kind || 'Cluster'}${onsetTag}: ${al.message || al.drift_kind || 'Drift detected'}`));
      }
      alertBox.append(ul);
      wrap.append(alertBox);
    }

    for (const cluster of clusters) {
      const card = el('article', `h3ccs-matrix-cluster${cluster.drifted ? ' is-drifted' : ''}`);
      card.dataset.clusterId = String(cluster.cluster_id || '');
      const cHead = el('div', 'h3ccs-scene-head');
      const titleWrap = el('div', 'h3ccs-scene-title-wrap');
      titleWrap.append(
        el('span', 'h3ccs-badge h3ccs-badge-memory', cluster._kindLabel),
        el('h4', 'h3ccs-scene-title', String(cluster.cluster_id || 'Cluster')),
      );
      if (cluster.drifted) {
        const onsetLabel = Number.isInteger(cluster.drift_onset_index)
          ? CONTINUITY_SHEET_COPY.driftOnsetBadge(cluster.drift_onset_index + 1)
          : 'Drift detected';
        titleWrap.append(el('span', 'h3ccs-badge h3ccs-badge-warn', onsetLabel));
      } else {
        titleWrap.append(el('span', 'h3ccs-badge h3ccs-badge-ok', 'Consistent'));
      }
      cHead.append(titleWrap);
      card.append(cHead);

      const indices = Array.isArray(cluster.clip_indices) ? cluster.clip_indices : [];
      const rootFid = Array.isArray(cluster.root_fidelity) ? cluster.root_fidelity : [];
      const adjFid = Array.isArray(cluster.adjacent_fidelity) ? cluster.adjacent_fidelity : [];
      const qual = Array.isArray(cluster.quality_health) ? cluster.quality_health : [];
      const cusum = Array.isArray(cluster.cusum_curve) ? cluster.cusum_curve : [];

      if (indices.length) {
        const tableWrap = el('div', 'h3ccs-matrix-table-wrap');
        const table = el('table', 'h3ccs-matrix-table');
        const thead = el('thead');
        const trHead = el('tr');
        for (const col of ['Clip', 'Root Fidelity', 'Adjacent', 'Quality', CONTINUITY_SHEET_COPY.driftScoreColumnLabel, 'Status']) {
          trHead.append(el('th', '', col));
        }
        thead.append(trHead);
        const tbody = el('tbody');
        indices.forEach((clipIdx, pos) => {
          const isOnset = Number.isInteger(cluster.drift_onset_index) && clipIdx === cluster.drift_onset_index;
          const isFlagged = Array.isArray(cluster.flagged_clip_indices) && cluster.flagged_clip_indices.includes(clipIdx);
          const tr = el('tr', isOnset ? 'is-onset' : '');
          tr.append(
            el('td', '', `Clip ${clipIdx + 1}`),
            el('td', '', formatPct(rootFid[pos])),
            el('td', '', formatPct(adjFid[pos])),
            el('td', '', formatPct(qual[pos])),
            el('td', '', formatNum(cusum[pos])),
            el('td', '', isOnset ? CONTINUITY_SHEET_COPY.driftOnsetStatus : (isFlagged ? 'Flagged' : 'Clean')),
          );
          tbody.append(tr);
        });
        table.append(thead, tbody);
        tableWrap.append(table);
        card.append(tableWrap);
      }

      wrap.append(card);
    }

    return wrap;
  }
}
