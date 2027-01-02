// Synchronized A/B dual-video stage player supporting Split Wipe, Side-by-side, and Rapid A/B Flip modes,
// arbitrary Take A/B candidate selection, continuity Lead-in audition, and [In, Out] range loop support.
// Zero ComfyUI imports: pure DOM so it runs cleanly in both browsers and Node unit tests.
import { setText } from './h3c_dom.mjs?v=59dbfd6fe908';
import { bindActionButton, syncToggleButton } from './h3c_a11y.mjs?v=07682f0adb7b';
import { decorateIcon, icon } from './h3c_icons.mjs?v=9c4c93a4ede6';
import { ensureThemeStyle } from './h3c_theme.mjs?v=51de5e61ad5a';
import { seedValue } from './h3c_project.mjs?v=13b1a5354f5a';
import * as model from './h3c_timeline_model.mjs?v=6d6580d5e2da';
import * as tracks from './h3c_tracks.mjs?v=9ff01949afc2';
import { applyVideoPitchPreserve, clampPlaybackRate, createReverseVideoStepper } from './h3c_partial_video.mjs?v=cfde8d7471d6';
import { createGuideSvgElement, StageViewportController } from './h3c_stage_viewport.mjs?v=19b6361a6830';
import { formatLabelWithShortcut, formatShortcutHint, resolvePrefsInput } from './h3c_shortcuts.mjs?v=3b3385518055';
import { VideoScopesDrawer } from './h3c_video_scopes.mjs?v=96af25537cd6';
import {
  normalizeColorGrade,
  isColorGradeActive,
  normalizeLookLut,
  ColorGradeController,
} from './h3c_color_grade.mjs?v=162dab8eee06';

const STYLE_ID = 'h3ccmp-style';
export const DRIFT_THRESHOLD_SEC = 0.06;
export const COMPARE_FPS = 24;
export const COMPARE_LAYOUTS = Object.freeze(['wipe', 'side-by-side', 'flip']);
export const DEFAULT_LEAD_IN_SEC = 1.0;
const END_EPSILON_SEC = 0.012;
const WIPE_STEP = 2;
const WIPE_TOOLBAR_STEP = 5;
const WIPE_BIG_STEP = 10;
const SCRUB_FRAME_STEP = 1 / COMPARE_FPS;
const SCRUB_BIG_STEP = 1;
const WIPE_PRESETS = [25, 50, 75];
const STAGE_CLICK_SUPPRESS_MS = 50;

const CSS = `
.h3ccmp-root {
  position: relative; display: flex; flex-direction: column;
  width: 100%; height: 100%; min-width: 0; min-height: 0;
  background: var(--h3c-media-bg); color: var(--h3c-text); font: 12px/1.3 system-ui, sans-serif;
  user-select: none; --h3ccmp-wipe: 50%;
}
.h3ccmp-root * { box-sizing: border-box; }
.h3ccmp-root [hidden] { display: none !important; }
.h3ccmp-root .h3ci-sr {
  position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px;
  overflow: hidden; clip-path: inset(50%); white-space: nowrap;
}
.h3ccmp-stage {
  position: relative; flex: 1 1 auto; min-width: 0; min-height: 0;
  overflow: hidden; background: var(--h3c-media-bg); touch-action: none;
}
.h3ccmp-pane {
  position: absolute; inset: 0; width: 100%; height: 100%;
  min-width: 0; min-height: 0; overflow: hidden; background: var(--h3c-media-bg);
}
.h3ccmp-viewport {
  position: absolute; inset: 0; width: 100%; height: 100%;
  transform-origin: center center; will-change: transform;
}
.h3ccmp-video {
  display: block; width: 100%; height: 100%;
  object-fit: contain; background: var(--h3c-media-bg);
}
.h3ccmp-grade-canvas {
  position: absolute; inset: 0; width: 100%; height: 100%;
  object-fit: contain; z-index: 4; pointer-events: none;
}
.h3ccmp-grade-banner {
  position: absolute; left: 10px; right: 10px; bottom: 10px; z-index: 6;
  padding: 5px 10px; border-radius: 6px; font-size: 11px; font-weight: 500;
  line-height: 1.35; pointer-events: none;
  background: var(--h3c-warning-surface);
  border: 1px solid var(--h3c-warning-border);
  color: var(--h3c-warning-text);
}
.h3ccmp-root[data-layout="wipe"] .h3ccmp-stage {
  cursor: col-resize;
}
.h3ccmp-root[data-layout="wipe"] .h3ccmp-pane-left {
  z-index: 1;
  clip-path: inset(0 calc(100% - var(--h3ccmp-wipe)) 0 0);
}
.h3ccmp-root[data-layout="wipe"] .h3ccmp-pane-right {
  z-index: 2;
  clip-path: inset(0 0 0 var(--h3ccmp-wipe));
}
.h3ccmp-root[data-layout="side-by-side"] .h3ccmp-stage {
  display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 4px;
  background: var(--h3c-surface-recessed);
}
.h3ccmp-root[data-layout="side-by-side"] .h3ccmp-pane {
  position: relative; inset: auto; clip-path: none;
}
.h3ccmp-root[data-layout="side-by-side"] .h3ccmp-pane-left { order: 1; }
.h3ccmp-root[data-layout="side-by-side"] .h3ccmp-pane-right { order: 2; }
.h3ccmp-root[data-layout="side-by-side"] .h3ccmp-divider { display: none !important; }
.h3ccmp-root[data-layout="flip"] .h3ccmp-stage { cursor: pointer; }
.h3ccmp-root[data-layout="wipe"] .h3ccmp-stage.is-pannable,
.h3ccmp-root[data-layout="flip"] .h3ccmp-stage.is-pannable,
.h3ccmp-root .h3ccmp-stage.is-pannable {
  cursor: grab;
}
.h3ccmp-root[data-layout="wipe"] .h3ccmp-stage.is-panning,
.h3ccmp-root[data-layout="flip"] .h3ccmp-stage.is-panning,
.h3ccmp-root .h3ccmp-stage.is-panning {
  cursor: grabbing;
}
.h3ccmp-root[data-layout="flip"] .h3ccmp-pane {
  position: absolute; inset: 0; clip-path: none;
}
.h3ccmp-root[data-layout="flip"] .h3ccmp-divider { display: none !important; }
.h3ccmp-root[data-layout="flip"] .h3ccmp-tag { max-width: calc(100% - 16px); left: 8px; right: auto; }
.h3ccmp-lead-wrap {
  position: absolute; inset: 0;
  background: var(--h3c-media-bg); pointer-events: none;
}
.h3ccmp-lead-video {
  position: relative; z-index: 2;
  display: block; width: 100%; height: 100%;
  object-fit: contain; background: var(--h3c-media-bg);
}
.h3ccmp-lead-tag {
  position: absolute; bottom: 10px; left: 50%; transform: translateX(-50%); z-index: 5;
  padding: 2px 10px; border-radius: 999px; font-size: 11px; font-weight: 600;
  background: var(--h3c-warning-surface); border: 1px solid var(--h3c-warning-border);
  color: var(--h3c-warning-text); white-space: nowrap; pointer-events: none;
}
.h3ccmp-tag {
  position: absolute; top: 8px; z-index: 5; max-width: calc(50% - 16px);
  padding: 2px 8px; border-radius: 4px; font-size: 11px; font-weight: 600;
  letter-spacing: .01em; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  background: var(--h3c-overlay-scrim); border: 1px solid rgba(255, 255, 255, 0.14);
  color: var(--h3c-text-strong); pointer-events: none;
}
.h3ccmp-error {
  position: absolute; inset: 0; z-index: 4;
  display: flex; align-items: center; justify-content: center;
  padding: 36px 12px 12px;
  background: rgba(11, 14, 20, 0.84);
}
.h3ccmp-root[data-layout="wipe"] .h3ccmp-pane-left .h3ccmp-error {
  right: auto; width: var(--h3ccmp-wipe);
}
.h3ccmp-root[data-layout="wipe"] .h3ccmp-pane-right .h3ccmp-error {
  left: auto; width: calc(100% - var(--h3ccmp-wipe));
}
.h3ccmp-error-card {
  display: flex; flex-direction: column; align-items: center; gap: 6px;
  max-width: min(260px, 100%); padding: 12px 14px; text-align: center;
  border-radius: 8px; background: var(--h3c-surface-card);
  border: 1px solid var(--h3c-danger-surface-border);
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.45);
}
.h3ccmp-error-title {
  font-size: 12px; font-weight: 600; color: var(--h3c-danger-text);
  overflow-wrap: anywhere;
}
.h3ccmp-error-detail {
  font-size: 11px; line-height: 1.35; color: var(--h3c-text-muted);
  overflow-wrap: anywhere;
}
.h3ccmp-error-retry,
.h3cx-studio .h3ccmp-error-retry:not([role=tab]) {
  margin-top: 2px; min-height: 28px; padding: 4px 12px;
  font-size: 11px; font-weight: 600; border-radius: 5px;
  background: var(--h3b-pressed); border: 1px solid var(--h3b-pressed-line);
  color: var(--h3c-accent-text); cursor: pointer;
}
.h3ccmp-error-retry:hover:not(:disabled),
.h3cx-studio .h3ccmp-error-retry:not([role=tab]):hover:not(:disabled) {
  background: var(--h3b-accent); border-color: var(--h3b-accent-hover-line);
  color: var(--h3c-text-on-accent);
}
.h3ccmp-error-retry:disabled,
.h3cx-studio .h3ccmp-error-retry:not([role=tab]):disabled {
  opacity: 0.6; cursor: default;
}
.h3ccmp-pane-left .h3ccmp-tag { left: 8px; }
.h3ccmp-pane-right .h3ccmp-tag { right: 8px; }
.h3ccmp-root[data-layout="side-by-side"] .h3ccmp-tag { max-width: calc(100% - 16px); }
.h3ccmp-root[data-layout="side-by-side"] .h3ccmp-pane-right .h3ccmp-tag { left: 8px; right: auto; }
.h3ccmp-tag-a { border-color: var(--h3b-pressed-line); color: var(--h3c-accent-text); }
.h3ccmp-tag-b { border-color: var(--h3c-success-border); color: var(--h3c-success-text); }
.h3ccmp-divider {
  position: absolute; top: 0; bottom: 0; left: var(--h3ccmp-wipe); z-index: 5;
  width: 24px; transform: translateX(-50%); cursor: col-resize; touch-action: none;
  display: flex; align-items: center; justify-content: center;
}
.h3ccmp-divider::before {
  content: ''; position: absolute; top: 0; bottom: 0; left: 50%; width: 2px;
  transform: translateX(-50%); background: rgba(235, 241, 250, 0.92);
  box-shadow: 0 0 6px rgba(0, 0, 0, 0.85);
}
.h3ccmp-handle {
  position: relative; z-index: 1; display: inline-flex; align-items: center; justify-content: center;
  width: 28px; height: 28px; border-radius: 999px;
  background: var(--h3c-overlay-scrim); border: 1.5px solid var(--h3c-text-strong);
  color: var(--h3c-text-strong); font-size: 12px; font-weight: 700; line-height: 1;
  box-shadow: 0 2px 10px rgba(0, 0, 0, 0.65);
  transition: transform .12s ease, border-color .12s ease, background-color .12s ease;
}
.h3ccmp-divider:hover .h3ccmp-handle,
.h3ccmp-divider.is-dragging .h3ccmp-handle {
  background: var(--h3b-pressed); border-color: var(--h3c-focus-color); transform: scale(1.06);
}
.h3ccmp-divider:focus-visible .h3ccmp-handle {
  outline: var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset: 2px; background: var(--h3b-pressed); border-color: var(--h3c-focus-color);
}
.h3ccmp-scrubber-bar {
  flex: 0 0 auto; display: flex; align-items: center; gap: 8px;
  padding: 5px 10px; background: var(--h3c-surface-low);
  border-top: 1px solid var(--h3c-border); z-index: 6;
}
.h3ccmp-playback {
  flex: 0 0 auto; display: inline-flex; align-items: center; gap: 4px; order: 1;
}
.h3ccmp-scrubber-bar .h3ct-button,
.h3cx-studio .h3ccmp-scrubber-bar .h3ct-button:not([role=tab]) {
  min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px);
  padding: 2px 7px; font-size: 11px; line-height: 1.2;
  border-radius: 5px; white-space: nowrap;
  display: inline-flex; align-items: center; justify-content: center;
}
.h3ccmp-scrubber-bar .h3ccmp-play,
.h3cx-studio .h3ccmp-scrubber-bar .h3ccmp-play:not([role=tab]),
.h3cx-studio .h3ccmp-scrubber-bar .h3ccmp-play.h3ci-button:not([role=tab]):has(>.h3ci-sr) {
  min-width: 28px; padding: 2px 6px !important;
  color: var(--h3c-text); background: var(--h3c-surface-raised);
  border-color: var(--h3c-border-control, var(--h3c-border));
}
.h3ccmp-scrubber-bar .h3ccmp-play:not([aria-pressed="true"]):hover:not(:disabled),
.h3cx-studio .h3ccmp-scrubber-bar .h3ccmp-play.h3ci-button:not([role=tab]):has(>.h3ci-sr):not([aria-pressed="true"]):hover:not(:disabled) {
  color: var(--h3c-text-strong); background: var(--h3c-surface-hover);
  border-color: var(--h3c-border-strong, var(--h3c-border));
}
.h3ccmp-scrubber-bar .h3ccmp-play svg {
  width: 14px; height: 14px; flex: 0 0 14px;
}
.h3ccmp-scrubber-bar .h3ccmp-play[aria-pressed="true"],
.h3ccmp-scrubber-bar .h3ccmp-play[aria-pressed="true"]:hover:not(:disabled),
.h3cx-studio .h3ccmp-scrubber-bar .h3ccmp-play:not([role=tab])[aria-pressed="true"],
.h3cx-studio .h3ccmp-scrubber-bar .h3ccmp-play:not([role=tab])[aria-pressed="true"]:hover:not(:disabled),
.h3cx-studio .h3ccmp-scrubber-bar .h3ccmp-play.h3ci-button:not([role=tab]):has(>.h3ci-sr)[aria-pressed="true"],
.h3cx-studio .h3ccmp-scrubber-bar .h3ccmp-play.h3ci-button:not([role=tab]):has(>.h3ci-sr)[aria-pressed="true"]:hover:not(:disabled) {
  background: var(--h3b-pressed); border-color: var(--h3b-pressed-line); color: var(--h3c-accent-text);
}
.h3ccmp-scrubber-bar .h3ccmp-step-back,
.h3ccmp-scrubber-bar .h3ccmp-step-fwd {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-variant-numeric: tabular-nums;
}
.h3ccmp-time-group { display: contents; }
.h3ccmp-time {
  flex: 0 0 auto; white-space: nowrap;
  font: 500 11px/1.25 ui-monospace, SFMono-Regular, Menlo, monospace;
  font-variant-numeric: tabular-nums; letter-spacing: .02em;
}
.h3ccmp-time-current { color: var(--h3c-text-strong); order: 2; }
.h3ccmp-time-sep {
  display: none; flex: 0 0 auto; color: var(--h3c-text-muted);
  font: 500 11px/1.25 ui-monospace, SFMono-Regular, Menlo, monospace;
}
.h3ccmp-time-duration { color: var(--h3c-text-muted); order: 4; }
.h3ccmp-scrubber-wrap {
  position: relative; flex: 1 1 auto; min-width: 60px; order: 3;
  display: flex; align-items: center; min-height: 20px;
}
.h3ccmp-range-fill {
  position: absolute; top: 6px; bottom: 6px; border-radius: 3px;
  background: var(--h3c-accent-surface-hover); border: 1px solid var(--h3b-accent-line);
  pointer-events: none; z-index: 1;
}
.h3ccmp-cut-tick {
  position: absolute; top: 1px; bottom: 1px; width: 2px; transform: translateX(-1px);
  background: var(--h3c-warning-accent); z-index: 2; pointer-events: none;
}
.h3ccmp-cut-label {
  position: absolute; top: -8px; left: 4px;
  font: 700 9px/1 ui-monospace, SFMono-Regular, monospace;
  color: var(--h3c-warning-text); letter-spacing: 0.04em; white-space: nowrap;
}
.h3ccmp-scrubber {
  position: relative; z-index: 3; flex: 1 1 auto; min-width: 60px; width: 100%; height: 18px; margin: 0;
  accent-color: var(--h3b-accent); cursor: pointer;
}
.h3ccmp-scrubber:focus-visible {
  outline: var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset: 2px; border-radius: 3px;
}
.h3ccmp-scrubber:disabled { opacity: 0.45; cursor: default; }
.h3ccmp-pickers {
  display: inline-flex; align-items: center; gap: 4px; min-width: 0;
}
.h3ccmp-select {
  min-width: 110px; max-width: 190px; min-height: var(--h3c-target-min, 24px); height: 24px;
  padding: 1px 6px; border-radius: 4px;
  border: 1px solid var(--h3c-border-control, var(--h3c-border));
  background: var(--h3c-surface-recessed); color: var(--h3c-text);
  font: 500 11px/1.2 ui-monospace, SFMono-Regular, Menlo, monospace;
  color-scheme: dark; cursor: pointer;
}
.h3ccmp-select:hover:not(:disabled) {
  border-color: var(--h3c-border-strong, var(--h3c-border)); color: var(--h3c-text-strong);
}
.h3ccmp-select:focus-visible {
  outline: var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset);
}
.h3ccmp-controls .h3ccmp-lead-in[aria-pressed="true"],
.h3cx-studio .h3ccmp-controls .h3ccmp-lead-in:not([role=tab])[aria-pressed="true"] {
  background: var(--h3c-success-surface); border-color: var(--h3c-success-border); color: var(--h3c-success-text);
}
.h3ccmp-controls {
  flex: 0 0 auto; display: flex; align-items: center; flex-wrap: wrap; gap: 6px;
  padding: 5px 8px; background: var(--h3c-surface-low);
  border-top: 1px solid var(--h3c-border); z-index: 6;
}
.h3ccmp-controls-primary,
.h3ccmp-primary-actions,
.h3ccmp-controls-secondary,
.h3ccmp-controls-secondary-track {
  display: contents;
}
.h3ccmp-layout-group { order: 1; }
.h3ccmp-controls-secondary-track > * { order: 2; }
.h3ccmp-spacer { order: 3; }
.h3ccmp-primary-actions > * { order: 4; }
.h3ccmp-group {
  display: inline-flex; align-items: center; gap: 2px; padding: 2px;
  border-radius: var(--h3c-control-radius); background: var(--h3c-surface-recessed); border: 1px solid var(--h3c-border);
}
.h3ccmp-group-label {
  padding: 0 5px; font-size: 11px; color: var(--h3c-text-muted); white-space: nowrap;
}
.h3ccmp-controls .h3ct-button,
.h3cx-studio .h3ccmp-controls .h3ct-button:not([role=tab]) {
  min-width: 24px; min-height: 24px; padding: 2px 8px; font-size: 11px; line-height: 1.2;
  border-radius: 4px; white-space: nowrap;
}
.h3ccmp-group .h3ct-button,
.h3cx-studio .h3ccmp-group .h3ct-button:not([role=tab]) {
  border-color: transparent; background: transparent; color: var(--h3b-muted);
}
.h3ccmp-group .h3ct-button:disabled,
.h3cx-studio .h3ccmp-group .h3ct-button:not([role=tab]):disabled {
  opacity: 0.42; cursor: default;
}
.h3ccmp-group .h3ct-button:not([aria-pressed="true"]):hover:not(:disabled),
.h3cx-studio .h3ccmp-group .h3ct-button:not([role=tab]):not([aria-pressed="true"]):hover:not(:disabled) {
  color: var(--h3c-text-strong); background: var(--h3c-surface-hover); border-color: transparent;
}
.h3ccmp-group .h3ct-button[aria-pressed="true"],
.h3ccmp-group .h3ct-button[aria-pressed="true"]:hover:not(:disabled),
.h3cx-studio .h3ccmp-group .h3ct-button:not([role=tab])[aria-pressed="true"],
.h3cx-studio .h3ccmp-group .h3ct-button:not([role=tab])[aria-pressed="true"]:hover:not(:disabled) {
  background: var(--h3b-pressed); border-color: var(--h3b-pressed-line); color: var(--h3c-accent-text);
}
.h3ccmp-controls .h3ccmp-swap[aria-pressed="true"],
.h3cx-studio .h3ccmp-controls .h3ccmp-swap:not([role=tab])[aria-pressed="true"] {
  background: var(--h3b-pressed); border-color: var(--h3b-pressed-line); color: var(--h3c-accent-text);
}
.h3ccmp-controls .h3ccmp-scopes,
.h3cx-studio .h3ccmp-controls .h3ccmp-scopes:not([role=tab]) {
  display: inline-flex; align-items: center; gap: 4px;
}
.h3ccmp-controls .h3ccmp-scopes svg {
  width: 14px; height: 14px; flex: 0 0 14px;
}
.h3ccmp-controls .h3ccmp-scopes[aria-pressed="true"],
.h3ccmp-controls .h3ccmp-scopes[aria-pressed="true"]:hover:not(:disabled),
.h3cx-studio .h3ccmp-controls .h3ccmp-scopes:not([role=tab])[aria-pressed="true"],
.h3cx-studio .h3ccmp-controls .h3ccmp-scopes:not([role=tab])[aria-pressed="true"]:hover:not(:disabled) {
  background: var(--h3b-accent); border-color: var(--h3b-accent-line); color: var(--h3c-text-on-accent); font-weight: 600;
}
@media (forced-colors: active) {
  .h3ccmp-controls .h3ccmp-scopes[aria-pressed="true"] {
    background: var(--h3c-forced-active-bg, Highlight);
    color: var(--h3c-forced-active-text, HighlightText);
    border-color: var(--h3c-state-active-border, Highlight);
  }
}
.h3ccmp-spacer { flex: 1 1 auto; min-width: 4px; }
.h3ccmp-viewport-controls {
  display: inline-flex; align-items: center; gap: 4px; flex: 0 0 auto;
}
.h3ccmp-controls .h3csp-select {
  min-height: var(--h3c-target-min, 24px); height: 24px;
  padding: 1px 6px; border-radius: 4px;
  border: 1px solid var(--h3c-border-control, var(--h3c-border));
  background: var(--h3c-surface-recessed); color: var(--h3c-text);
  font: 500 11px/1.2 system-ui, sans-serif; font-variant-numeric: tabular-nums;
  color-scheme: dark;
}
.h3ccmp-controls .h3csp-select:hover:not(:disabled) {
  border-color: var(--h3c-border-strong, var(--h3c-border)); color: var(--h3c-text-strong);
  background: var(--h3c-surface-hover);
}
.h3ccmp-controls .h3csp-select:focus-visible {
  outline: var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset);
}
.h3ccmp-controls .h3ccmp-use-b,
.h3cx-studio .h3ccmp-controls .h3ccmp-use-b:not([role=tab]) {
  background: var(--h3b-pressed); border-color: var(--h3b-accent-line); color: var(--h3c-accent-text); font-weight: 600;
}
.h3ccmp-controls .h3ccmp-use-b:hover:not(:disabled),
.h3cx-studio .h3ccmp-controls .h3ccmp-use-b:not([role=tab]):hover:not(:disabled) {
  background: var(--h3b-accent); border-color: var(--h3b-accent-hover-line); color: var(--h3c-text-on-accent);
}
@media (max-width: 600px), (max-width: 1100px) and (max-height: 500px) {
  .h3ccmp-scrubber-bar {
    flex-wrap: wrap; row-gap: 6px; column-gap: 6px; padding: 8px;
  }
  .h3ccmp-playback { order: 1; margin-right: auto; gap: 4px; }
  .h3ccmp-time-group {
    display: inline-flex; align-items: center; gap: 3px;
    flex: 0 0 auto; white-space: nowrap; order: 2;
  }
  .h3ccmp-time { font-size: 10px; letter-spacing: 0; }
  .h3ccmp-time-current { order: 1; }
  .h3ccmp-time-sep { display: inline; order: 2; font-size: 10px; }
  .h3ccmp-time-duration { order: 3; }
  .h3ccmp-scrubber-wrap { order: 3; flex: 1 0 100%; width: 100%; }
  .h3ccmp-scrubber { height: 28px; }
  .h3ccmp-select,
  .h3ccmp-controls .h3csp-select { min-height: 36px; height: 36px; font-size: 12px; border-radius: 8px; }
  .h3ccmp-controls {
    flex-direction: column; align-items: stretch; flex-wrap: nowrap;
    overflow: visible; gap: 6px; padding: 6px 8px;
  }
  .h3ccmp-controls-primary {
    display: flex; align-items: center; justify-content: space-between;
    gap: 6px; width: 100%; min-width: 0;
  }
  .h3ccmp-layout-group { order: 0; flex: 0 1 auto; min-width: 0; }
  .h3ccmp-controls .h3ccmp-spacer { display: none; }
  .h3ccmp-primary-actions {
    display: inline-flex; align-items: center; gap: 4px;
    flex: 0 0 auto; order: 0;
  }
  .h3ccmp-primary-actions > * { order: 0; }
  .h3ccmp-controls-secondary {
    position: relative; display: block; width: 100%; min-width: 0; overflow: hidden;
  }
  .h3ccmp-controls-secondary::before,
  .h3ccmp-controls-secondary::after {
    content: ''; position: absolute; top: 0; bottom: 0; width: 28px;
    pointer-events: none; z-index: 2; opacity: 0; transition: opacity 0.14s ease;
  }
  .h3ccmp-controls-secondary::before {
    left: 0;
    background: linear-gradient(to right, var(--h3c-surface-low) 18%, transparent);
  }
  .h3ccmp-controls-secondary::after {
    right: 0;
    background: linear-gradient(to left, var(--h3c-surface-low) 18%, transparent);
  }
  .h3ccmp-controls-secondary[data-overflow-left="true"]::before { opacity: 1; }
  .h3ccmp-controls-secondary[data-overflow-right="true"]::after { opacity: 1; }
  .h3ccmp-controls-secondary-track {
    display: flex; align-items: center; flex-wrap: nowrap; gap: 6px;
    overflow-x: auto; overscroll-behavior-x: contain; scrollbar-width: none;
  }
  .h3ccmp-controls-secondary-track::-webkit-scrollbar { display: none; }
  .h3ccmp-controls-secondary-track > * { flex: 0 0 auto; order: 0; }
  .h3ccmp-controls .h3ct-button,
  .h3cx-studio .h3ccmp-controls .h3ct-button:not([role=tab]) {
    min-height: 36px; padding: 4px 10px; font-size: 12px; border-radius: 8px;
  }
  .h3ccmp-controls-primary .h3ct-button,
  .h3cx-studio .h3ccmp-controls-primary .h3ct-button:not([role=tab]) {
    min-height: 36px; padding: 4px 7px; font-size: 11.5px;
  }
  .h3ccmp-error-retry,
  .h3cx-studio .h3ccmp-error-retry:not([role=tab]) {
    min-height: 36px; padding: 6px 14px; font-size: 12px; border-radius: 8px;
  }
}
@media (pointer: coarse), (max-width: 600px), (max-width: 1100px) and (max-height: 500px) {
  .h3ccmp-scrubber-bar .h3ct-button,
  .h3cx-studio .h3ccmp-scrubber-bar .h3ct-button:not([role=tab]),
  .h3cx-studio .h3ccmp-scrubber-bar .h3ccmp-play.h3ci-button:not([role=tab]):has(>.h3ci-sr) {
    min-width: var(--h3c-target-coarse, 44px); min-height: var(--h3c-target-coarse, 44px);
    padding: 6px 10px !important; font-size: 12px; border-radius: 8px;
  }
  .h3ccmp-scrubber-bar .h3ccmp-play svg { width: 16px; height: 16px; flex: 0 0 16px; }
}
@media (pointer: coarse) {
  .h3ccmp-divider { width: 44px; }
  .h3ccmp-handle { width: 34px; height: 34px; }
  .h3ccmp-scrubber { height: 32px; }
}
`;

function ensureStyle() {
  ensureThemeStyle();
  if (typeof document === 'undefined' || !document.head || document.getElementById(STYLE_ID)) return;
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

function isDescendantOrSelf(container, target) {
  if (!container || !target) return false;
  if (container === target) return true;
  if (typeof container.contains === 'function') return Boolean(container.contains(target));
  let cur = target.parentNode;
  while (cur) {
    if (cur === container) return true;
    cur = cur.parentNode;
  }
  return false;
}

function clamp(value, min, max) {
  const n = Number(value);
  if (!Number.isFinite(n)) return min;
  return Math.max(min, Math.min(max, n));
}

function clampToDuration(time, duration) {
  const safe = Number.isFinite(time) ? Math.max(0, time) : 0;
  return Number.isFinite(duration) && duration >= 0 ? Math.min(safe, duration) : safe;
}

const pad2 = (n) => String(Math.max(0, Math.floor(n))).padStart(2, '0');

const whenStamp = (created) => (typeof created === 'string' && created.length >= 16
  ? `${created.slice(5, 10)} ${created.slice(11, 16)}`
  : String(created || 'unknown time'));

const seedLabel = (seed) => (seedValue(seed) !== undefined ? `seed ${seed}` : 'no seed');

function formatClock(sec, fps = COMPARE_FPS) {
  const rate = Number.isFinite(fps) && fps > 0 ? fps : COMPARE_FPS;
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
    ...(file.v != null ? { v: String(file.v) } : {}),
  });
  return `/view?${params.toString()}`;
}

export function describeCandidate(candidate, { compact = false, slot = '', index = -1 } = {}) {
  if (!candidate) return '';
  const { take, isActive } = candidate;
  const slotPrefix = slot ? `${slot.toUpperCase()}: ` : '';
  if (compact) {
    const base = isActive ? 'Active' : (index > 0 ? `Take ${index + 1}` : 'Saved');
    const seed = seedValue(take?.seed);
    const detail = take?.imported
      ? (take.source_name || 'Imported')
      : (seed !== undefined ? `${seed}` : whenStamp(take?.created));
    const tag = take?.tag ? ` · ${take.tag}` : '';
    return `${slotPrefix}${base} (${detail})${tag}`;
  }
  const prefix = isActive ? 'Active' : 'Saved';
  const origin = take?.imported
    ? (take.source_name ? `Imported (${take.source_name})` : 'Imported')
    : `${whenStamp(take?.created)} · ${seedLabel(take?.seed)}`;
  const rating = Number(take?.rating) > 0 ? ` · ${'★'.repeat(take.rating)}` : '';
  const tag = take?.tag ? ` · ${take.tag}` : '';
  const fit = !isActive && take?.usable === false ? ' · [Unusable]' : '';
  return `${slotPrefix}${prefix} · ${origin}${rating}${tag}${fit}`;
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
  if (!part && !section?.panel?.list?.found) return false;
  if (part?.error) return false;
  return resolveSectionCandidates(section, part).length >= 2;
}

export function pickDefaultPair(candidates, preferredTakeB = null) {
  if (!Array.isArray(candidates) || candidates.length === 0) return { indexA: 0, indexB: 0 };
  if (candidates.length === 1) return { indexA: 0, indexB: 0 };

  const indexA = 0;
  if (preferredTakeB) {
    const matchIdx = candidates.findIndex((c, idx) => idx !== indexA && (
      c.take === preferredTakeB
      || (preferredTakeB.folder && c.take?.folder === preferredTakeB.folder)
      || (!c.isActive && preferredTakeB.created && c.take?.created === preferredTakeB.created)
    ));
    if (matchIdx >= 0) return { indexA, indexB: matchIdx };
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
  return { indexA, indexB: bestIdx >= 0 ? bestIdx : 1 };
}

function extractStatusMedia(entry, { preferStack = true } = {}) {
  if (!entry || typeof entry !== 'object' || entry.status === 'missing') return null;
  const stackFile = entry.stack?.file ?? (entry.stack?.filename ? entry.stack : null);
  const videoFile = entry.video?.file ?? (entry.video?.filename ? entry.video : null);
  if (preferStack && stackFile) {
    return {
      file: stackFile,
      stacked: true,
      fps: Number(entry.stack?.fps || entry.video?.fps) || model.FPS,
      frames: Number(entry.stack?.frames) || 0,
      headHandleFrames: Math.max(0, Math.trunc(Number(entry.stack?.head_handle_frames) || 0)),
      tailHandleFrames: Math.max(0, Math.trunc(Number(entry.stack?.tail_handle_frames) || 0)),
    };
  }
  if (videoFile) {
    return {
      file: videoFile,
      stacked: false,
      fps: Number(entry.video?.fps) || model.FPS,
      frames: Number(entry.video?.frames) || 0,
      headHandleFrames: 0,
      tailHandleFrames: 0,
    };
  }
  if (stackFile) {
    return {
      file: stackFile,
      stacked: true,
      fps: Number(entry.stack?.fps) || model.FPS,
      frames: Number(entry.stack?.frames) || 0,
      headHandleFrames: Math.max(0, Math.trunc(Number(entry.stack?.head_handle_frames) || 0)),
      tailHandleFrames: Math.max(0, Math.trunc(Number(entry.stack?.tail_handle_frames) || 0)),
    };
  }
  return null;
}

/**
 * Resolves the 1.0s preceding-clip continuity lead-in window for Clip takes, Bridge takes, and Patch takes.
 * Accepts either a TakesPanel `section` or a plain target `{ kind, boxId, patchId }`.
 */
export function resolvePrecedingLeadIn(editor, sectionOrTarget, { leadInSec = DEFAULT_LEAD_IN_SEC } = {}) {
  const state = editor?.state;
  const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
  const panel = sectionOrTarget?.panel;
  const kind = sectionOrTarget?.kind ?? (sectionOrTarget?.patch ? 'patch' : sectionOrTarget?.bridge ? 'bridge' : 'box');
  const boxId = sectionOrTarget?.boxId ?? panel?.list?.box ?? panel?.patchTarget?.boxId ?? editor?.box?.()?.id ?? null;
  const boxIndex = boxes.findIndex((b) => b?.id === boxId);
  if (boxIndex < 0) {
    return { available: false, reason: 'Clip not found in Timeline.' };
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
    const patchId = sectionOrTarget?.patchId ?? panel?.list?.patch ?? panel?.patchTarget?.patchId ?? null;
    const curBox = boxes[boxIndex];
    const patch = curBox?.patches?.find?.((p) => p?.id === patchId) ?? null;
    const patchIn = Number.isInteger(patch?.in_frame) ? patch.in_frame : 0;
    const curTrimIn = Number.isInteger(curBox?.trim_in) && curBox.trim_in > 0 ? curBox.trim_in : 0;
    if (patchIn > curTrimIn) {
      const curMedia = extractStatusMedia(statusForIndex(boxIndex), { preferStack: false });
      const curUrl = curMedia ? resolveTakeViewUrl(curMedia.file, viewUrl) : '';
      if (curMedia && curUrl) {
        const fps = curMedia.fps || model.FPS;
        const endSec = patchIn / fps;
        const startSec = Math.max(curTrimIn / fps, endSec - windowSec);
        const durationSec = Math.max(0, endSec - startSec);
        if (durationSec > 1e-4) {
          const curGrade = normalizeColorGrade(curBox?.color_grade);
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
            ...(curGrade && isColorGradeActive(curGrade) ? { colorGrade: curGrade } : {}),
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
  const prevMedia = extractStatusMedia(statusForIndex(prevIndex), { preferStack: true });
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
    const headHandle = Math.max(0, Math.trunc(Number(prevMedia.headHandleFrames) || 0));
    const tailHandle = Math.max(0, Math.trunc(Number(prevMedia.tailHandleFrames) || 0));
    const minSec = headHandle / model.FPS;
    const hasHandles = headHandle > 0 || tailHandle > 0;
    const endFrames = (hasHandles || visible > 0)
      ? (headHandle + visible)
      : (prevMedia.frames > 0 ? prevMedia.frames : visible);
    const endFps = (hasHandles || visible > 0) ? model.FPS : fps;
    endSec = Math.max(minSec, endFrames / endFps);
    startSec = Math.max(minSec, endSec - windowSec);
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

  const prevGrade = normalizeColorGrade(prevBox?.color_grade);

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
    ...(prevGrade && isColorGradeActive(prevGrade) ? { colorGrade: prevGrade } : {}),
    label: `Pre-roll Clip ${prevIndex + 1} (${durationSec.toFixed(1)}s)`,
    reason: '',
  };
}

export function formatCompareTimecode(seconds, fps = COMPARE_FPS) {
  if (!Number.isFinite(seconds) || seconds < 0) return '--:--.-- · f--';
  const rate = Number.isFinite(fps) && fps > 0 ? fps : COMPARE_FPS;
  const frame = Math.max(0, Math.round(seconds * rate));
  const totalSec = Math.floor(frame / rate);
  const mm = pad2(Math.floor(totalSec / 60));
  const ss = pad2(totalSec % 60);
  const ff = pad2(frame % rate);
  return `${mm}:${ss}.${ff} · f${frame}`;
}

function normalizeLayout(layout) {
  if (layout === 'side-by-side' || layout === 'side') return 'side-by-side';
  if (layout === 'flip') return 'flip';
  return 'wipe';
}

export class ComparePlayer {
  constructor({
    srcA = '',
    srcB = '',
    labelA = 'A · Active',
    labelB = 'B · Saved',
    layout = 'wipe',
    wipe = 50,
    audioSource = 'a',
    swapped = false,
    canUseB = true,
    useBTitle = 'Promote Take B to active take',
    candidates = null,
    indexA = 0,
    indexB = 1,
    leadIn = null,
    leadInEnabled = false,
    range = null,
    dataset = {},
    colorGrade = null,
    leadInColorGrade = null,
    lookLut = null,
    lutCache = null,
    fetchImpl = null,
    onColorGradeStatus = null,
    shortcutPrefs = null,
    onTimeChange = null,
    onStateChange = null,
    onStep = null,
    onUseTakeB = null,
    onExit = null,
    onLayoutChange = null,
    onAudioChange = null,
    onSwapChange = null,
    onWipeChange = null,
    onCandidatesChange = null,
    onLeadInChange = null,
    viewerZoom = 'fit',
    viewerGuide = 'off',
    isViewerInteractionBlocked = null,
    onViewerTransformChange = null,
    onViewerPrefsChange = null,
  } = {}) {
    ensureStyle();
    this._onTimeChange = onTimeChange;
    this._onStateChange = onStateChange;
    this._onStep = onStep;
    this._onUseTakeB = onUseTakeB;
    this._onExit = onExit;
    this._onLayoutChange = onLayoutChange;
    this._onAudioChange = onAudioChange;
    this._onSwapChange = onSwapChange;
    this._onWipeChange = onWipeChange;
    this._onCandidatesChange = onCandidatesChange;
    this._onLeadInChange = onLeadInChange;
    this._onColorGradeStatus = typeof onColorGradeStatus === 'function' ? onColorGradeStatus : null;
    this.shortcutPrefs = resolvePrefsInput(shortcutPrefs);
    this._colorGrade = normalizeColorGrade(colorGrade);
    this._leadInColorGrade = normalizeColorGrade(leadInColorGrade);
    this._lookLut = normalizeLookLut(lookLut);
    this._gradeBypass = false;
    this._fetchImpl = typeof fetchImpl === 'function'
      ? fetchImpl
      : (typeof fetch === 'function' ? fetch.bind(globalThis) : null);

    this._destroyed = false;
    this._rafId = null;
    this._loop = false;
    this._playbackRate = 1;
    this._layout = normalizeLayout(layout);
    this._flipSide = 'a';
    this._wipe = clamp(wipe, 0, 100);
    this._audioSource = ['a', 'b', 'mute'].includes(audioSource) ? audioSource : 'a';
    this._swapped = Boolean(swapped);
    this._labelA = labelA || 'A · Active';
    this._labelB = labelB || 'B · Saved';
    this._candidates = Array.isArray(candidates) ? candidates.slice() : [];
    this._indexA = Number.isInteger(indexA) ? indexA : 0;
    this._indexB = Number.isInteger(indexB) ? indexB : (this._candidates.length > 1 ? 1 : 0);
    this._leadIn = leadIn && typeof leadIn === 'object' ? { ...leadIn } : { available: false, reason: 'No preceding clip available.' };
    this._leadInEnabled = Boolean(leadInEnabled && this._leadIn.available);
    this._inLeadInPhase = this._leadInActive();
    this._leadCursorSec = 0;
    this._leadReverseStepper = null;
    this._range = range && typeof range === 'object' ? { ...range } : null;
    this._pendingTimeA = null;
    this._pendingTimeB = null;
    this._dragging = false;
    this._dragPointerId = null;
    this._canUseB = Boolean(canUseB);
    this._useBTitle = useBTitle || 'Promote Take B to active take';
    this._useBusy = false;
    this._useBusyLabel = 'Loading takes…';
    this._scrubbing = false;
    this._scrubPointerId = null;
    this._lastScrubSeekTime = null;
    this._suppressStageClickUntil = 0;
    this._suppressMediaErrors = false;
    this._mediaErrors = { videoA: null, videoB: null, leadVideoA: null, leadVideoB: null };
    this._mediaUrls = { videoA: '', videoB: '', leadVideoA: '', leadVideoB: '' };
    this._overflowRafId = null;
    this._overflowObserver = null;
    this._overflowListeners = [];
    this.dataset = { view: 'compare', ...dataset };

    const root = this.root = el('div', 'h3ccmp-root');
    root.dataset.layout = this._layout;

    const stage = this.stage = el('div', 'h3ccmp-stage');

    // Two panes: paneA holds videoA (master clock), paneB holds videoB (follower).
    // Swap A/B reassigns pane-left / pane-right classes without recreating videos.
    this.paneA = el('div', 'h3ccmp-pane');
    this.paneB = el('div', 'h3ccmp-pane');

    this.videoA = this._createVideo('a');
    this.videoB = this._createVideo('b');

    this.leadWrapA = el('div', 'h3ccmp-lead-wrap h3ccmp-lead-wrap-a');
    this.leadWrapA.hidden = true;
    this.leadVideoA = this._createLeadVideo('a');
    this.leadTagA = el('span', 'h3ccmp-lead-tag');
    this.leadWrapA.append(this.leadVideoA, this.leadTagA);

    this.leadWrapB = el('div', 'h3ccmp-lead-wrap h3ccmp-lead-wrap-b');
    this.leadWrapB.hidden = true;
    this.leadVideoB = this._createLeadVideo('b');
    this.leadTagB = el('span', 'h3ccmp-lead-tag');
    this.leadWrapB.append(this.leadVideoB, this.leadTagB);

    this.tagA = el('span', 'h3ccmp-tag h3ccmp-tag-a', this._labelA);
    this.tagB = el('span', 'h3ccmp-tag h3ccmp-tag-b', this._labelB);

    this.viewportA = el('div', 'h3ccmp-viewport h3ccmp-viewport-a');
    this.gradeCanvasA = document.createElement('canvas');
    this.gradeCanvasA.className = 'h3ccmp-grade-canvas h3ccmp-grade-canvas-a';
    this.gradeCanvasA.hidden = true;
    this.gradeCanvasA.setAttribute('aria-hidden', 'true');
    this.guidesSvgA = createGuideSvgElement('h3csp-guides');
    this.viewportA.append(this.videoA, this.leadWrapA, this.gradeCanvasA, this.guidesSvgA);

    this.viewportB = el('div', 'h3ccmp-viewport h3ccmp-viewport-b');
    this.gradeCanvasB = document.createElement('canvas');
    this.gradeCanvasB.className = 'h3ccmp-grade-canvas h3ccmp-grade-canvas-b';
    this.gradeCanvasB.hidden = true;
    this.gradeCanvasB.setAttribute('aria-hidden', 'true');
    this.guidesSvgB = createGuideSvgElement('h3csp-guides');
    this.viewportB.append(this.videoB, this.leadWrapB, this.gradeCanvasB, this.guidesSvgB);

    this._gradeWarningBanner = el('div', 'h3ccmp-grade-banner');
    this._gradeWarningBanner.dataset.role = 'color-grade-warning';
    this._gradeWarningBanner.setAttribute('role', 'status');
    this._gradeWarningBanner.setAttribute('aria-live', 'polite');
    this._gradeWarningBanner.hidden = true;

    this._gradeController = new ColorGradeController({
      lutCache,
      fetchImpl: this._fetchImpl,
      onRenderRequest: () => this.renderColorGradeFrame(),
      onStatusChange: (status) => this._applyColorGradeStatus(status),
    });
    const paneAEntry = this._gradeController.mountPane('a', this.gradeCanvasA);
    const paneBEntry = this._gradeController.mountPane('b', this.gradeCanvasB);
    this._gradeRendererA = paneAEntry?.renderer ?? null;
    this._gradeRendererB = paneBEntry?.renderer ?? null;

    const errA = this._createErrorOverlay('a');
    this.errorOverlayA = errA.overlay;
    this.errorTitleA = errA.titleEl;
    this.errorDetailA = errA.detailEl;
    this.errorRetryA = errA.retryBtn;

    const errB = this._createErrorOverlay('b');
    this.errorOverlayB = errB.overlay;
    this.errorTitleB = errB.titleEl;
    this.errorDetailB = errB.detailEl;
    this.errorRetryB = errB.retryBtn;

    this.paneA.append(this.viewportA, this.errorOverlayA, this.tagA);
    this.paneB.append(this.viewportB, this.errorOverlayB, this.tagB);

    // Keyboard-accessible split-wipe divider (role="slider")
    this.divider = el('div', 'h3ccmp-divider');
    this.divider.tabIndex = 0;
    this.divider.setAttribute('role', 'slider');
    this.divider.setAttribute('aria-label', 'Split wipe position');
    this.divider.setAttribute('aria-orientation', 'horizontal');
    this.divider.setAttribute('aria-valuemin', '0');
    this.divider.setAttribute('aria-valuemax', '100');
    this.handle = el('span', 'h3ccmp-handle', '↔');
    this.handle.setAttribute('aria-hidden', 'true');
    this.divider.append(this.handle);
    this._bindDivider();

    stage.append(this.paneA, this.paneB, this.divider, this._gradeWarningBanner);

    this._viewportController = new StageViewportController({
      root: this.root,
      stage: this.stage,
      getTransformTargets: () => [this.viewportA, this.viewportB],
      getGuideTargets: () => {
        const inLead = this._leadInActive() && this._inLeadInPhase;
        const vidA = (inLead && Number(this.leadVideoA?.videoWidth) > 0) ? this.leadVideoA : this.videoA;
        const vidB = (inLead && this._layout === 'side-by-side' && Number(this.leadVideoB?.videoWidth) > 0)
          ? this.leadVideoB : this.videoB;
        const containerA = this._layout === 'side-by-side' ? this.paneA : this.stage;
        const containerB = this._layout === 'side-by-side' ? this.paneB : this.stage;
        return [
          {
            svg: this.guidesSvgA,
            container: containerA,
            videoWidth: Number(vidA?.videoWidth) || 0,
            videoHeight: Number(vidA?.videoHeight) || 0,
          },
          {
            svg: this.guidesSvgB,
            container: containerB,
            videoWidth: Number(vidB?.videoWidth) || 0,
            videoHeight: Number(vidB?.videoHeight) || 0,
          },
        ];
      },
      measurePanBounds: () => {
        if (this._layout === 'side-by-side') {
          const rectA = this.paneA?.getBoundingClientRect?.();
          if (rectA && rectA.width > 0 && rectA.height > 0) {
            return {width: rectA.width, height: rectA.height};
          }
        }
        return null;
      },
      getActiveVideoDims: () => {
        const inLead = this._leadInActive() && this._inLeadInPhase;
        const vid = inLead
          ? (Number(this.leadVideoA?.videoWidth) > 0 ? this.leadVideoA : this.videoA)
          : (this._layout === 'flip' && this._flipSide === 'b' ? this.videoB : this.videoA);
        return {
          width: Number(vid?.videoWidth) || 0,
          height: Number(vid?.videoHeight) || 0,
        };
      },
      viewerZoom,
      viewerGuide,
      isInteractionBlocked: isViewerInteractionBlocked,
      shouldIgnorePointerDown: (event) => Boolean(
        this._dragging
        || this._scrubbing
        || isDescendantOrSelf(this.divider, event?.target)
        || isDescendantOrSelf(this.errorOverlayA, event?.target)
        || isDescendantOrSelf(this.errorOverlayB, event?.target)
      ),
      shouldIgnoreDblClick: (event) => Boolean(
        isDescendantOrSelf(this.divider, event?.target)
        || isDescendantOrSelf(this.errorOverlayA, event?.target)
        || isDescendantOrSelf(this.errorOverlayB, event?.target)
      ),
      onTransformChange: onViewerTransformChange,
      onPrefsChange: onViewerPrefsChange,
    });
    this._zoomSelect = this._viewportController.zoomSelect;
    this._zoomCustomOption = this._viewportController.zoomCustomOption;
    this._guideSelect = this._viewportController.guideSelect;

    const makeBtn = (label, title, onClick, className = '') => {
      const node = el('button', `h3ct-button ${className}`.trim(), label);
      node.type = 'button';
      if (title) node.title = title;
      bindActionButton(node, (event) => {
        event?.preventDefault?.();
        onClick(event);
      });
      return node;
    };

    // Embedded seek scrubber bar directly above comparison controls
    const scrubberBar = this.scrubberBar = el('div', 'h3ccmp-scrubber-bar');
    const playbackGroup = this.playbackGroup = el('div', 'h3ccmp-playback');
    playbackGroup.setAttribute('role', 'group');
    playbackGroup.setAttribute('aria-label', 'Comparison playback');
    this.playButton = makeBtn('', 'Play (Space)', () => { this.togglePlayback()?.catch?.(() => {}); }, 'h3ccmp-play');
    decorateIcon(this.playButton, 'play', 'Play');
    this.stepBackButton = makeBtn('-1f', 'Previous frame (-1f)', () => this.stepFrames(-1), 'h3ccmp-step-back');
    this.stepBackButton.setAttribute('aria-description', 'Previous frame');
    this.stepForwardButton = makeBtn('+1f', 'Next frame (+1f)', () => this.stepFrames(1), 'h3ccmp-step-fwd');
    this.stepForwardButton.setAttribute('aria-description', 'Next frame');
    playbackGroup.append(this.playButton, this.stepBackButton, this.stepForwardButton);

    this.timeGroup = el('span', 'h3ccmp-time-group');
    this.timeCurrentEl = el('span', 'h3ccmp-time h3ccmp-time-current', formatCompareTimecode(0));
    this.timeSepEl = el('span', 'h3ccmp-time-sep', '/');
    this.timeSepEl.setAttribute('aria-hidden', 'true');
    const scrubberWrap = this.scrubberWrap = el('div', 'h3ccmp-scrubber-wrap');
    this.rangeFillEl = el('div', 'h3ccmp-range-fill');
    this.rangeFillEl.hidden = true;
    this.cutTickEl = el('div', 'h3ccmp-cut-tick');
    this.cutTickEl.hidden = true;
    this.cutTickEl.append(el('span', 'h3ccmp-cut-label', 'CUT'));
    this.scrubber = el('input', 'h3ccmp-scrubber');
    this.scrubber.type = 'range';
    this.scrubber.min = '0';
    this.scrubber.max = '0';
    this.scrubber.step = String(SCRUB_FRAME_STEP);
    this.scrubber.value = '0';
    this.scrubber.disabled = true;
    this.scrubber.setAttribute('aria-label', 'Seek comparison playback');
    this.scrubber.setAttribute('aria-valuetext', formatCompareTimecode(0));
    this.scrubber.dataset.playbackScrubber = 'true';
    scrubberWrap.append(this.rangeFillEl, this.cutTickEl, this.scrubber);
    this.timeDurationEl = el('span', 'h3ccmp-time h3ccmp-time-duration', formatCompareTimecode(NaN));
    this.timeGroup.append(this.timeCurrentEl, this.timeSepEl, this.timeDurationEl);
    scrubberBar.append(playbackGroup, this.timeGroup, scrubberWrap);
    this._bindScrubber();

    // Bottom comparison control bar
    const controls = this.controls = el('div', 'h3ccmp-controls');
    controls.setAttribute('role', 'toolbar');
    controls.setAttribute('aria-label', 'A/B comparison controls');

    const controlsPrimary = this.controlsPrimary = el('div', 'h3ccmp-controls-primary');
    const controlsSecondary = this.controlsSecondary = el('div', 'h3ccmp-controls-secondary');
    controlsSecondary.dataset.overflowLeft = 'false';
    controlsSecondary.dataset.overflowRight = 'false';
    const controlsSecondaryTrack = this.controlsSecondaryTrack = el('div', 'h3ccmp-controls-secondary-track');

    const layoutGroup = this.layoutGroup = el('div', 'h3ccmp-group h3ccmp-layout-group');
    layoutGroup.setAttribute('role', 'group');
    layoutGroup.setAttribute('aria-label', 'Comparison layout');
    this.wipeButton = makeBtn('Wipe', 'Split-wipe overlay with draggable divider (2)', () => this.setLayout('wipe'), 'h3ccmp-layout-wipe');
    this.sideBySideButton = makeBtn('Side-by-side', 'Equal-width side-by-side comparison (1)', () => this.setLayout('side-by-side'), 'h3ccmp-layout-sbs');
    this.flipButton = makeBtn('Flip', 'Full-frame Rapid A/B Flip — click stage or press F to toggle (3)', () => this.setLayout('flip'), 'h3ccmp-layout-flip');
    layoutGroup.append(this.wipeButton, this.sideBySideButton, this.flipButton);

    const wipeGroup = this.wipeGroup = el('div', 'h3ccmp-group h3ccmp-wipe-group');
    wipeGroup.setAttribute('role', 'group');
    wipeGroup.setAttribute('aria-label', 'Split wipe position');
    this.wipeStepLeftButton = makeBtn('-5%', 'Move split wipe left 5%', () => this.setWipe(this._wipe - WIPE_TOOLBAR_STEP), 'h3ccmp-wipe-step-left');
    this.wipeStepLeftButton.setAttribute('aria-label', 'Move split wipe left 5%');
    this.wipePresetButtons = WIPE_PRESETS.map((pct) => {
      const btn = makeBtn(`${pct}%`, `Set split wipe to ${pct}%`, () => this.setWipe(pct), `h3ccmp-wipe-preset h3ccmp-wipe-${pct}`);
      btn.setAttribute('aria-label', `Set split wipe to ${pct}%`);
      return { pct, button: btn };
    });
    this.wipeStepRightButton = makeBtn('+5%', 'Move split wipe right 5%', () => this.setWipe(this._wipe + WIPE_TOOLBAR_STEP), 'h3ccmp-wipe-step-right');
    this.wipeStepRightButton.setAttribute('aria-label', 'Move split wipe right 5%');
    wipeGroup.append(
      this.wipeStepLeftButton,
      ...this.wipePresetButtons.map(({ button }) => button),
      this.wipeStepRightButton,
    );

    // Arbitrary Take A / Take B candidate pickers
    const pickersGroup = this.pickersGroup = el('div', 'h3ccmp-pickers');
    this.selectA = el('select', 'h3ccmp-select h3ccmp-select-a');
    this.selectA.setAttribute('aria-label', 'Take A');
    this.selectA.title = 'Choose Take A candidate';
    this.selectB = el('select', 'h3ccmp-select h3ccmp-select-b');
    this.selectB.setAttribute('aria-label', 'Take B');
    this.selectB.title = 'Choose Take B candidate';
    this._onSelectAChange = () => {
      const idx = Number(this.selectA.value);
      if (Number.isInteger(idx)) this.setTakeA(idx);
    };
    this._onSelectBChange = () => {
      const idx = Number(this.selectB.value);
      if (Number.isInteger(idx)) this.setTakeB(idx);
    };
    this.selectA.addEventListener('change', this._onSelectAChange);
    this.selectB.addEventListener('change', this._onSelectBChange);
    pickersGroup.append(this.selectA, this.selectB);

    this.leadInButton = makeBtn('Lead-in', 'Pre-roll preceding clip before the cut (P)', () => this.toggleLeadIn(), 'h3ccmp-lead-in');

    this.swapButton = makeBtn('Swap A/B', 'Swap left and right takes (S)', () => this.toggleSwap(), 'h3ccmp-swap');

    const audioGroup = el('div', 'h3ccmp-group');
    audioGroup.setAttribute('role', 'group');
    audioGroup.setAttribute('aria-label', 'Audio source');
    audioGroup.append(el('span', 'h3ccmp-group-label', 'Audio'));
    this.audioAButton = makeBtn('A', 'Audition Take A audio', () => this.setAudioSource('a'), 'h3ccmp-audio-a');
    this.audioBButton = makeBtn('B', 'Audition Take B audio', () => this.setAudioSource('b'), 'h3ccmp-audio-b');
    this.audioMuteButton = makeBtn('Mute', 'Mute both takes (M)', () => this.setAudioSource('mute'), 'h3ccmp-audio-mute');
    audioGroup.append(this.audioAButton, this.audioBButton, this.audioMuteButton);

    this._scopesDrawer = new VideoScopesDrawer({
      storageNamespace: 'compare',
      compareMode: true,
      getSources: (selectedSource) => this._getScopeSources(selectedSource),
      isPlaying: () => !this.paused,
      onToggle: () => {
        this._syncScopesButton();
        this.syncViewerLayout();
      },
    });

    this.scopesButton = makeBtn('', 'Show live video scopes', () => this.toggleScopes(), 'h3ccmp-scopes');
    this.scopesButton.setAttribute('aria-controls', this._scopesDrawer.id);
    this.scopesButton.append(icon('scopes'), el('span', '', 'Scopes'));
    this._syncScopesButton();

    const viewportControls = this.viewportControls = el('div', 'h3ccmp-viewport-controls');
    viewportControls.append(this._viewportController.zoomSelect, this._viewportController.guideSelect, this.scopesButton);

    const spacer = el('span', 'h3ccmp-spacer');

    this.useBButton = makeBtn('Use Take B', this._useBTitle, () => {
      if (!this.useBButton.disabled) this._onUseTakeB?.();
    }, 'h3ccmp-use-b');
    this._applyUseBButton();

    this.exitButton = makeBtn('Exit', 'Exit A/B comparison (Esc)', () => this._onExit?.(), 'h3ccmp-exit');

    const primaryActions = this.primaryActions = el('div', 'h3ccmp-primary-actions');
    primaryActions.append(this.useBButton, this.exitButton);
    controlsPrimary.append(layoutGroup, spacer, primaryActions);
    controlsSecondaryTrack.append(wipeGroup, pickersGroup, this.leadInButton, audioGroup, this.swapButton, viewportControls);
    controlsSecondary.append(controlsSecondaryTrack);
    controls.append(controlsPrimary, controlsSecondary);
    root.append(stage, scrubberBar, controls, this._scopesDrawer.root);
    this._syncShortcutTooltips();

    this._bindVideoEvents();
    const onScopeFrameEvent = () => {
      if (!this._destroyed) {
        this.renderColorGradeFrame({ refreshScopes: !this.paused ? false : true });
        this._scopesDrawer?.sampleNow();
      }
    };
    for (const vid of [this.videoA, this.videoB, this.leadVideoA, this.leadVideoB]) {
      if (!vid) continue;
      vid.addEventListener('seeked', onScopeFrameEvent);
      vid.addEventListener('loadeddata', onScopeFrameEvent);
      this._listeners.push([vid, 'seeked', onScopeFrameEvent], [vid, 'loadeddata', onScopeFrameEvent]);
    }
    this._bindControlsOverflow();
    this._applyPaneSides();
    this._applyWipe();
    this._applyLayout();
    this._applyAudio();
    this._syncCandidatePickers();
    this._syncLeadInControls();
    this.updateSources({
      srcA, srcB, labelA: this._labelA, labelB: this._labelB,
      canUseB, useBTitle, candidates: this._candidates, indexA: this._indexA, indexB: this._indexB,
      leadIn: this._leadIn, range: this._range, dataset, preserveTime: false,
    });
    this._syncPlayButton();
    this._syncScrubber(0);
    this._syncErrorOverlays();
    this._scheduleSecondaryOverflowSync();
  }

  _createVideo(slot) {
    const video = el('video', `h3ccmp-video h3ccmp-video-${slot}`);
    video.preload = 'metadata';
    video.playsInline = true;
    video.controls = false;
    video.dataset.compareSlot = slot;
    return video;
  }

  _createLeadVideo(slot) {
    const video = el('video', `h3ccmp-lead-video h3ccmp-lead-video-${slot}`);
    video.preload = 'auto';
    video.playsInline = true;
    video.controls = false;
    video.muted = true;
    video.dataset.compareLeadSlot = slot;
    return video;
  }

  _createErrorOverlay(paneSlot) {
    const overlay = el('div', `h3ccmp-error h3ccmp-error-${paneSlot}`);
    overlay.setAttribute('role', 'alert');
    overlay.hidden = true;
    const card = el('div', 'h3ccmp-error-card');
    const titleEl = el('div', 'h3ccmp-error-title');
    const detailEl = el('div', 'h3ccmp-error-detail');
    const retryBtn = el('button', 'h3ct-button h3ccmp-error-retry', 'Retry');
    retryBtn.type = 'button';
    bindActionButton(retryBtn, (event) => {
      event?.preventDefault?.();
      event?.stopPropagation?.();
      this._retryPaneMedia(paneSlot);
    });
    overlay.addEventListener('click', (event) => {
      event?.stopPropagation?.();
    });
    card.append(titleEl, detailEl, retryBtn);
    overlay.append(card);
    return { overlay, titleEl, detailEl, retryBtn };
  }

  _mediaErrorDetail(video) {
    const code = video?.error?.code;
    if (code === 1) return 'Loading was interrupted before playback started.';
    if (code === 2) return 'Network error while fetching the video stream.';
    if (code === 3) return 'This video stream could not be decoded.';
    if (code === 4) return 'This video format or source is not available.';
    return 'The video stream failed to load or decode.';
  }

  _mediaLabelForKey(key) {
    if (key === 'videoA') return this._labelA || 'A · Active';
    if (key === 'videoB') return this._labelB || 'B · Saved';
    const clipNum = this._leadIn?.clipNumber;
    const base = clipNum != null ? `Lead-in (Clip ${clipNum})` : 'Lead-in';
    return key === 'leadVideoB' ? `${base} · B` : `${base} · A`;
  }

  _activePaneErrorKey(paneSlot) {
    const mainKey = paneSlot === 'b' ? 'videoB' : 'videoA';
    const leadKey = paneSlot === 'b' ? 'leadVideoB' : 'leadVideoA';
    if (this._leadInActive() && this._inLeadInPhase) {
      if (this._mediaErrors[leadKey]) return leadKey;
      if (this._mediaErrors[mainKey]) return mainKey;
      return null;
    }
    return this._mediaErrors[mainKey] ? mainKey : null;
  }

  _syncErrorOverlays() {
    const syncPane = (paneSlot, overlay, titleEl, detailEl, retryBtn) => {
      if (!overlay) return;
      const key = this._activePaneErrorKey(paneSlot);
      const err = key ? this._mediaErrors[key] : null;
      overlay.hidden = !err;
      if (!err) {
        delete overlay.dataset.errorMedia;
        return;
      }
      overlay.dataset.errorMedia = key;
      const label = this._mediaLabelForKey(key);
      setText(titleEl, `Couldn't load ${label}`);
      setText(detailEl, err.retrying ? 'Retrying video load…' : err.detail);
      if (retryBtn) {
        retryBtn.disabled = Boolean(err.retrying);
        setText(retryBtn, err.retrying ? 'Retrying…' : 'Retry');
        retryBtn.setAttribute('aria-label', `Retry loading ${label}`);
      }
    };
    syncPane('a', this.errorOverlayA, this.errorTitleA, this.errorDetailA, this.errorRetryA);
    syncPane('b', this.errorOverlayB, this.errorTitleB, this.errorDetailB, this.errorRetryB);
  }

  _setMediaError(key, video) {
    if (this._destroyed || this._suppressMediaErrors) return;
    const url = video?.getAttribute?.('src') || '';
    if (!url) return;
    this._mediaUrls[key] = url;
    this._mediaErrors[key] = {
      detail: this._mediaErrorDetail(video),
      retrying: false,
    };
    this._syncErrorOverlays();
  }

  _clearMediaError(key) {
    if (!this._mediaErrors?.[key]) return;
    this._mediaErrors[key] = null;
    this._syncErrorOverlays();
  }

  _clearAllMediaErrors() {
    if (!this._mediaErrors) return;
    this._mediaErrors.videoA = null;
    this._mediaErrors.videoB = null;
    this._mediaErrors.leadVideoA = null;
    this._mediaErrors.leadVideoB = null;
    this._syncErrorOverlays();
  }

  _retryPaneMedia(paneSlot) {
    if (this._destroyed) return;
    const key = this._activePaneErrorKey(paneSlot);
    if (!key) return;
    const video = this[key];
    if (!video) return;
    const url = video.getAttribute?.('src') || this._mediaUrls[key] || '';
    if (!url) return;
    if (this._mediaErrors[key]) {
      this._mediaErrors[key] = { ...this._mediaErrors[key], retrying: true };
      this._syncErrorOverlays();
    }
    this._mediaUrls[key] = url;
    video.src = url;
    try { video.load?.(); } catch {}
  }

  _bindControlsOverflow() {
    const track = this.controlsSecondaryTrack;
    if (!track) return;
    const onScrollOrResize = () => {
      if (this._destroyed) return;
      this._syncSecondaryOverflow();
    };
    this._overflowListeners = [[track, 'scroll', onScrollOrResize, { passive: true }]];
    const win = track.ownerDocument?.defaultView ?? (typeof window !== 'undefined' ? window : null);
    if (win && typeof win.addEventListener === 'function') {
      this._overflowListeners.push([win, 'resize', onScrollOrResize]);
    }
    for (const [node, type, fn, opts] of this._overflowListeners) {
      node.addEventListener(type, fn, opts);
    }
    if (typeof ResizeObserver === 'function') {
      this._overflowObserver = new ResizeObserver(onScrollOrResize);
      try { this._overflowObserver.observe(track); } catch {}
    }
  }

  _syncSecondaryOverflow() {
    const wrap = this.controlsSecondary;
    const track = this.controlsSecondaryTrack;
    if (!wrap || !track) return;
    const scrollLeft = Number(track.scrollLeft) || 0;
    const scrollWidth = Number(track.scrollWidth) || 0;
    const clientWidth = Number(track.clientWidth) || 0;
    const maxScroll = Math.max(0, scrollWidth - clientWidth);
    const hasLeft = scrollLeft > 1;
    const hasRight = maxScroll > 1 && scrollLeft < maxScroll - 1;
    wrap.dataset.overflowLeft = String(hasLeft);
    wrap.dataset.overflowRight = String(hasRight);
  }

  _scheduleSecondaryOverflowSync() {
    this._syncSecondaryOverflow();
    if (this._destroyed || typeof requestAnimationFrame !== 'function') return;
    if (this._overflowRafId != null && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(this._overflowRafId);
    }
    this._overflowRafId = requestAnimationFrame(() => {
      this._overflowRafId = null;
      if (!this._destroyed) this._syncSecondaryOverflow();
    });
  }

  _applyVideoRate(video, rate) {
    if (!video) return;
    try {
      if (video.defaultPlaybackRate !== rate) video.defaultPlaybackRate = rate;
    } catch {}
    try {
      if (video.playbackRate !== rate) video.playbackRate = rate;
    } catch {}
  }

  _bindVideoEvents() {
    const isMetaReady = (video, event) => {
      if (video.readyState != null && video.readyState < 1) return false;
      if (event?.type === 'durationchange' && !Number.isFinite(video.duration)) return false;
      return true;
    };
    const onMetaA = (event) => {
      if (this._destroyed) return;
      if (event?.type === 'loadedmetadata') this._clearMediaError('videoA');
      this._applyVideoRate(this.videoA, this._playbackRate);
      if (this._pendingTimeA != null && isMetaReady(this.videoA, event)) {
        const t = clampToDuration(this._pendingTimeA, this.videoA.duration);
        this._pendingTimeA = null;
        this.videoA.currentTime = t;
        if (this._pendingTimeB == null) this._syncFollower({ force: true });
      }
      const displayTime = this._pendingTimeA != null ? this._pendingTimeA : this.currentTime;
      this._syncScrubber(displayTime);
      this._onTimeChange?.(displayTime);
      this._viewportController?.syncLayout();
    };
    const onMetaB = (event) => {
      if (this._destroyed) return;
      if (event?.type === 'loadedmetadata') this._clearMediaError('videoB');
      this._applyVideoRate(this.videoB, this._playbackRate);
      if (isMetaReady(this.videoB, event)) {
        const target = this._pendingTimeB != null
          ? this._pendingTimeB
          : (this._pendingTimeA != null ? this._pendingTimeA : (Number(this.videoA.currentTime) || 0));
        this._pendingTimeB = null;
        this.videoB.currentTime = clampToDuration(target, this.videoB.duration);
      }
      this._syncScrubber(this._pendingTimeA != null ? this._pendingTimeA : this.currentTime);
      this._viewportController?.syncLayout();
    };
    const onTimeA = () => {
      if (this._destroyed || this._inLeadInPhase) return;
      const cur = this.virtualTime;
      this._syncScrubber(cur);
      this._onTimeChange?.(this.currentTime);
    };
    const onPlayA = () => {
      if (this._destroyed || this._inLeadInPhase) return;
      this._startSyncLoop();
      this._syncPlayButton();
      this._scopesDrawer?.notifyPlaybackState(true);
      this._onStateChange?.();
    };
    const onPauseA = () => {
      if (this._destroyed || this._inLeadInPhase) return;
      this._stopSyncLoop();
      if (!this.videoB.paused) this.videoB.pause?.();
      this._syncFollower({ force: true });
      this._syncPlayButton();
      this._scopesDrawer?.notifyPlaybackState(false);
      this._scopesDrawer?.sampleNow();
      this._onStateChange?.();
    };
    const onEndedA = () => {
      if (this._destroyed || this._inLeadInPhase) return;
      this._stopSyncLoop();
      if (this._loop) {
        const bounds = this._loopBoundsSec();
        this.seekVirtual(bounds.startSec);
        this.play();
        return;
      }
      if (!this.videoB.paused) this.videoB.pause?.();
      this._syncPlayButton();
      this._scopesDrawer?.notifyPlaybackState(false);
      this._onStateChange?.();
    };
    const onEmptiedA = () => {
      if (this._destroyed) return;
      this._stopSyncLoop();
      if (!this.videoB.paused) this.videoB.pause?.();
      this._syncPlayButton();
      this._scopesDrawer?.notifyPlaybackState(false);
      this._onStateChange?.();
    };
    const onRateA = () => {
      if (this._destroyed) return;
      const rate = Number(this.videoA.playbackRate) || 1;
      this._playbackRate = rate;
      this._applyVideoRate(this.videoA, rate);
      this._applyVideoRate(this.videoB, rate);
      this._applyLeadInPlaybackRate();
      this._onStateChange?.();
    };
    const onLeadMeta = (key, video) => () => {
      if (this._destroyed) return;
      this._clearMediaError(key);
      this._applyLeadInPlaybackRate();
      if (this._leadInActive() && this._inLeadInPhase) {
        const leadTime = this._leadTimeForCursor(this._leadCursorSec);
        try { video.currentTime = leadTime; } catch {}
        this._applyAudio();
        if (!this.paused) {
          if (this._leadInReverse()) {
            if (video === this.leadVideoA && !this._leadReverseStepper?.isRunning?.()) {
              this._startLeadInPlayback();
            }
          } else if (video === this.leadVideoA || this._layout === 'side-by-side') {
            video.play?.()?.catch?.(() => {});
          }
        }
      }
      this._syncScrubber(this.virtualTime);
      this._viewportController?.syncLayout();
    };
    const onCanPlay = (key) => () => {
      if (this._destroyed) return;
      this._clearMediaError(key);
    };
    const onMediaError = (key, video) => () => {
      this._setMediaError(key, video);
    };
    const onLeadTimeA = () => {
      if (this._destroyed || !this._inLeadInPhase || !this._leadInActive()) return;
      if (this._leadReverseStepper?.isRunning?.()) return;
      const t = Number(this.leadVideoA.currentTime) || 0;
      if (this._leadInReverse()) {
        if (t <= this._leadIn.startSec + END_EPSILON_SEC) {
          this._enterTakePhaseFromLeadIn();
          return;
        }
      } else if (t >= this._leadIn.endSec - END_EPSILON_SEC) {
        this._enterTakePhaseFromLeadIn();
        return;
      }
      this._leadCursorSec = this._cursorForLeadTime(t);
      this._syncLeadOverlay();
      this._syncScrubber(this._leadCursorSec);
      this._onTimeChange?.(this.currentTime);
    };
    const onLeadEndedA = () => {
      if (this._destroyed || !this._inLeadInPhase || !this._leadInActive()) return;
      this._enterTakePhaseFromLeadIn();
    };

    this._listeners = [
      [this.videoA, 'loadedmetadata', onMetaA],
      [this.videoA, 'canplay', onCanPlay('videoA')],
      [this.videoA, 'error', onMediaError('videoA', this.videoA)],
      [this.videoA, 'durationchange', onMetaA],
      [this.videoA, 'timeupdate', onTimeA],
      [this.videoA, 'seeking', onTimeA],
      [this.videoA, 'seeked', onTimeA],
      [this.videoA, 'play', onPlayA],
      [this.videoA, 'pause', onPauseA],
      [this.videoA, 'ended', onEndedA],
      [this.videoA, 'emptied', onEmptiedA],
      [this.videoA, 'ratechange', onRateA],
      [this.videoB, 'loadedmetadata', onMetaB],
      [this.videoB, 'canplay', onCanPlay('videoB')],
      [this.videoB, 'error', onMediaError('videoB', this.videoB)],
      [this.videoB, 'durationchange', onMetaB],
      [this.leadVideoA, 'loadedmetadata', onLeadMeta('leadVideoA', this.leadVideoA)],
      [this.leadVideoA, 'canplay', onCanPlay('leadVideoA')],
      [this.leadVideoA, 'error', onMediaError('leadVideoA', this.leadVideoA)],
      [this.leadVideoB, 'loadedmetadata', onLeadMeta('leadVideoB', this.leadVideoB)],
      [this.leadVideoB, 'canplay', onCanPlay('leadVideoB')],
      [this.leadVideoB, 'error', onMediaError('leadVideoB', this.leadVideoB)],
      [this.leadVideoA, 'timeupdate', onLeadTimeA],
      [this.leadVideoA, 'ended', onLeadEndedA],
    ];
    for (const [node, type, fn] of this._listeners) node.addEventListener(type, fn);
  }

  _bindScrubber() {
    const onPointerDown = (event) => {
      if (this._destroyed) return;
      if (event.button != null && event.button !== 0) return;
      this._scrubbing = true;
      this._scrubPointerId = event.pointerId ?? null;
      this._lastScrubSeekTime = null;
    };
    const onPointerUp = (event) => {
      if (!this._scrubbing) return;
      if (this._scrubPointerId != null && event.pointerId != null && event.pointerId !== this._scrubPointerId) return;
      this._scrubbing = false;
      this._scrubPointerId = null;
    };
    const onInput = () => {
      if (this._destroyed) return;
      const target = Number(this.scrubber.value);
      if (!Number.isFinite(target)) return;
      this._lastScrubSeekTime = target;
      this.seekVirtual(target, { fromScrubber: true });
    };
    const onChange = () => {
      if (this._destroyed) return;
      const target = Number(this.scrubber.value);
      if (!Number.isFinite(target)) return;
      if (this._lastScrubSeekTime != null && Math.abs(target - this._lastScrubSeekTime) < 1e-6) {
        this._lastScrubSeekTime = null;
        return;
      }
      this._lastScrubSeekTime = null;
      this.seekVirtual(target, { fromScrubber: true });
    };
    const onKeyDown = (event) => {
      if (this._destroyed) return;
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      const dur = this._scrubberDuration();
      if (!(dur > 0)) return;
      const key = event.key;
      const step = event.shiftKey ? SCRUB_BIG_STEP : SCRUB_FRAME_STEP;
      const cur = this.virtualTime;
      let target = null;
      if (key === 'ArrowRight' || key === 'ArrowUp') target = clamp(cur + step, 0, dur);
      else if (key === 'ArrowLeft' || key === 'ArrowDown') target = clamp(cur - step, 0, dur);
      else if (key === 'PageUp') target = clamp(cur + SCRUB_BIG_STEP, 0, dur);
      else if (key === 'PageDown') target = clamp(cur - SCRUB_BIG_STEP, 0, dur);
      else if (key === 'Home') target = 0;
      else if (key === 'End') target = dur;
      if (target == null) return;
      event.preventDefault?.();
      event.stopPropagation?.();
      this.seekVirtual(target);
    };
    const win = this.scrubber.ownerDocument?.defaultView ?? (typeof window !== 'undefined' ? window : null);
    this._scrubberListeners = [
      [this.scrubber, 'pointerdown', onPointerDown],
      [this.scrubber, 'input', onInput],
      [this.scrubber, 'change', onChange],
      [this.scrubber, 'keydown', onKeyDown],
    ];
    if (win && typeof win.addEventListener === 'function') {
      this._scrubberListeners.push(
        [win, 'pointerup', onPointerUp],
        [win, 'pointercancel', onPointerUp],
      );
    }
    for (const [node, type, fn] of this._scrubberListeners) node.addEventListener(type, fn);
  }

  _leadInActive() {
    return Boolean(this._leadInEnabled && this._leadIn?.available && this._leadIn.durationSec > 0);
  }

  _seamSec() {
    return this._leadInActive() ? this._leadIn.durationSec : 0;
  }

  _takeEntrySec() {
    if (!this._leadInActive()) return 0;
    const fps = this._leadIn?.fps || COMPARE_FPS;
    return Math.max(0, (Number(this._leadIn?.takeEntryFrame) || 0) / fps);
  }

  _rawTakeDuration() {
    const durA = this.videoA?.duration;
    if (Number.isFinite(durA) && durA > 0) return durA;
    const durB = this.videoB?.duration;
    if (Number.isFinite(durB) && durB > 0) return durB;
    return 0;
  }

  _scrubberDuration() {
    const raw = this._rawTakeDuration();
    if (!this._leadInActive()) return raw;
    const takeSpan = raw > 0 ? Math.max(SCRUB_FRAME_STEP, raw - this._takeEntrySec()) : 0;
    return this._seamSec() + takeSpan;
  }

  _loopBoundsSec() {
    const total = this._scrubberDuration();
    if (!this._leadInActive() && this._range && Number.isFinite(this._range.inFrame) && Number.isFinite(this._range.outFrame) && this._range.outFrame > this._range.inFrame && total > 0) {
      const fps = Number.isFinite(this._range.fps) && this._range.fps > 0 ? this._range.fps : COMPARE_FPS;
      const lo = clamp(this._range.inFrame / fps, 0, total);
      const hi = clamp(this._range.outFrame / fps, lo + SCRUB_FRAME_STEP, total);
      return { startSec: lo, endSec: hi, isSubRange: true };
    }
    return { startSec: 0, endSec: total, isSubRange: false };
  }

  setShortcutPrefs(prefs = undefined) {
    this.shortcutPrefs = resolvePrefsInput(prefs ?? this.shortcutPrefs);
    this._syncShortcutTooltips();
    return this.shortcutPrefs;
  }

  _syncShortcutTooltips() {
    const prefs = this.shortcutPrefs ?? resolvePrefsInput('single');
    this._syncPlayButton();
    if (this.stepBackButton) {
      this.stepBackButton.title = formatLabelWithShortcut('Previous frame (-1f)', 'tcStepPrevFrame', prefs);
    }
    if (this.stepForwardButton) {
      this.stepForwardButton.title = formatLabelWithShortcut('Next frame (+1f)', 'tcStepNextFrame', prefs);
    }
    if (this.sideBySideButton) {
      this.sideBySideButton.title = formatLabelWithShortcut('Equal-width side-by-side comparison', 'tcModeSide', prefs);
    }
    if (this.wipeButton) {
      this.wipeButton.title = formatLabelWithShortcut('Split-wipe overlay with draggable divider', 'tcModeWipe', prefs);
    }
    if (this.flipButton) {
      const flipKey = formatShortcutHint('tcFlipAB', prefs);
      const flipBase = flipKey
        ? `Full-frame Rapid A/B Flip — click stage or press ${flipKey} to toggle`
        : 'Full-frame Rapid A/B Flip — click stage to toggle';
      this.flipButton.title = formatLabelWithShortcut(flipBase, 'tcModeFlip', prefs);
    }
    if (this.swapButton) {
      this.swapButton.title = formatLabelWithShortcut('Swap left and right takes', 'tcSwapAB', prefs);
    }
    if (this.audioMuteButton) {
      this.audioMuteButton.title = formatLabelWithShortcut('Mute both takes', 'tcToggleMute', prefs);
    }
    this._syncLeadInControls();
  }

  _syncPlayButton() {
    if (!this.playButton) return;
    const playing = !this.paused;
    syncToggleButton(this.playButton, {
      pressed: playing,
      label: 'Play',
      title: formatLabelWithShortcut(playing ? 'Pause' : 'Play', 'tcTogglePlay', this.shortcutPrefs ?? 'single'),
      iconKey: playing ? 'pause' : 'play',
      createIcon: icon,
    });
  }

  _syncScrubber(time = this.virtualTime, { fromScrubber = false } = {}) {
    if (!this.scrubber) return;
    const dur = this._scrubberDuration();
    const hasDuration = dur > 0;
    const safeTime = hasDuration ? clamp(time, 0, dur) : Math.max(0, Number(time) || 0);
    this.scrubber.max = String(hasDuration ? dur : 0);
    this.scrubber.disabled = !hasDuration;
    if (this.stepBackButton) this.stepBackButton.disabled = !hasDuration;
    if (this.stepForwardButton) this.stepForwardButton.disabled = !hasDuration;
    if (!this._scrubbing || fromScrubber) {
      this.scrubber.value = String(safeTime);
    }
    const rawScrub = Number(this.scrubber.value);
    const displayTime = (this._scrubbing && !fromScrubber && Number.isFinite(rawScrub))
      ? (dur > 0 ? clamp(rawScrub, 0, dur) : Math.max(0, rawScrub))
      : safeTime;
    const seam = this._seamSec();
    const curText = (this._leadInActive() && this._inLeadInPhase)
      ? `PRE −${formatClock(Math.max(0, seam - displayTime), this._leadIn?.fps || COMPARE_FPS)} · Clip ${this._leadIn.clipNumber}`
      : formatCompareTimecode(this._leadInActive() ? this._takeEntrySec() + Math.max(0, displayTime - seam) : displayTime);
    const durText = dur > 0 ? formatCompareTimecode(dur) : formatCompareTimecode(NaN);
    setText(this.timeCurrentEl, curText);
    setText(this.timeDurationEl, durText);
    this.scrubber.setAttribute('aria-valuetext', dur > 0 ? `${curText} of ${durText}` : curText);

    if (this.cutTickEl) {
      if (this._leadInActive() && dur > 0) {
        this.cutTickEl.hidden = false;
        if (this.cutTickEl.style) this.cutTickEl.style.left = `${((seam / dur) * 100).toFixed(2)}%`;
      } else {
        this.cutTickEl.hidden = true;
      }
    }
    if (this.rangeFillEl) {
      const r = this._range;
      if (r && Number.isFinite(r.inFrame) && Number.isFinite(r.outFrame) && r.outFrame > r.inFrame && dur > 0) {
        const fps = Number.isFinite(r.fps) && r.fps > 0 ? r.fps : COMPARE_FPS;
        const entrySec = this._takeEntrySec();
        const startVirtual = clamp(seam + (r.inFrame / fps) - entrySec, seam, dur);
        const endVirtual = clamp(seam + (r.outFrame / fps) - entrySec, startVirtual, dur);
        this.rangeFillEl.hidden = !(endVirtual > startVirtual);
        if (this.rangeFillEl.style) {
          this.rangeFillEl.style.left = `${((startVirtual / dur) * 100).toFixed(2)}%`;
          this.rangeFillEl.style.width = `${(((endVirtual - startVirtual) / dur) * 100).toFixed(2)}%`;
        }
      } else {
        this.rangeFillEl.hidden = true;
      }
    }
  }

  _applyUseBButton() {
    if (!this.useBButton) return;
    this.useBButton.disabled = this._useBusy || !this._canUseB;
    this.useBButton.setAttribute('aria-busy', String(this._useBusy));
    setText(this.useBButton, this._useBusy ? this._useBusyLabel : 'Use Take B');
    this.useBButton.title = this._useBusy ? 'Loading take list…' : this._useBTitle;
  }

  setUseBusy(busy, label = 'Loading takes…') {
    if (this._destroyed) return;
    this._useBusy = Boolean(busy);
    if (label) this._useBusyLabel = label;
    this._applyUseBButton();
  }

  _bindDivider() {
    const updateFromClientX = (clientX) => {
      const rect = this.stage.getBoundingClientRect?.();
      if (!rect || !(rect.width > 0)) return;
      const pct = ((clientX - rect.left) / rect.width) * 100;
      this.setWipe(pct);
    };

    const onPointerDown = (event) => {
      if (this._layout !== 'wipe') return;
      if (event.button != null && event.button !== 0) return;
      event.preventDefault?.();
      this._dragging = true;
      this._dragPointerId = event.pointerId ?? null;
      this.divider.classList.add('is-dragging');
      this.divider.focus?.();
      if (event.pointerId != null) {
        try { this.divider.setPointerCapture?.(event.pointerId); } catch {}
      }
      if (Number.isFinite(event.clientX)) updateFromClientX(event.clientX);
    };

    const onPointerMove = (event) => {
      if (!this._dragging) return;
      if (this._dragPointerId != null && event.pointerId != null && event.pointerId !== this._dragPointerId) return;
      if (Number.isFinite(event.clientX)) updateFromClientX(event.clientX);
    };

    const onPointerUp = (event) => {
      if (!this._dragging) return;
      if (this._dragPointerId != null && event.pointerId != null && event.pointerId !== this._dragPointerId) return;
      this._dragging = false;
      this._dragPointerId = null;
      this.divider.classList.remove('is-dragging');
      if (event.pointerId != null) {
        try { this.divider.releasePointerCapture?.(event.pointerId); } catch {}
      }
      this._suppressStageClickUntil = event.type === 'pointerup' ? Date.now() + STAGE_CLICK_SUPPRESS_MS : 0;
    };

    const onStageClick = (event) => {
      if (this._viewportController?.consumeSuppressedStageClick?.()) return;
      if (this._suppressStageClickUntil > 0) {
        const suppressed = Date.now() <= this._suppressStageClickUntil;
        this._suppressStageClickUntil = 0;
        if (suppressed) return;
      }
      if (event.button != null && event.button !== 0) return;
      if (event.target && (
        event.target === this.errorOverlayA || this.errorOverlayA?.contains?.(event.target)
        || event.target === this.errorOverlayB || this.errorOverlayB?.contains?.(event.target)
      )) return;
      if (this._layout === 'flip') {
        this.flipAB();
        return;
      }
      if (this._layout !== 'wipe') return;
      if (event.target && (event.target === this.divider || this.divider.contains?.(event.target))) return;
      if (!Number.isFinite(event.clientX)) return;
      updateFromClientX(event.clientX);
    };

    const onKeyDown = (event) => {
      if (this._layout !== 'wipe') return;
      const step = event.shiftKey ? WIPE_BIG_STEP : WIPE_STEP;
      let next = null;
      if (event.key === 'ArrowLeft') next = this._wipe - step;
      else if (event.key === 'ArrowRight') next = this._wipe + step;
      else if (event.key === 'Home') next = 0;
      else if (event.key === 'End') next = 100;
      if (next == null) return;
      event.preventDefault?.();
      event.stopPropagation?.();
      this.setWipe(next);
    };

    this._dividerListeners = [
      [this.divider, 'pointerdown', onPointerDown],
      [this.divider, 'pointermove', onPointerMove],
      [this.divider, 'pointerup', onPointerUp],
      [this.divider, 'pointercancel', onPointerUp],
      [this.divider, 'keydown', onKeyDown],
      [this.stage, 'click', onStageClick],
    ];
    for (const [node, type, fn] of this._dividerListeners) node.addEventListener(type, fn);
  }

  _applyPaneSides() {
    this.paneA.classList.toggle('h3ccmp-pane-left', !this._swapped);
    this.paneA.classList.toggle('h3ccmp-pane-right', this._swapped);
    this.paneB.classList.toggle('h3ccmp-pane-left', this._swapped);
    this.paneB.classList.toggle('h3ccmp-pane-right', !this._swapped);
    this.swapButton.setAttribute('aria-pressed', String(this._swapped));
  }

  _applyWipe() {
    const rounded = Math.round(this._wipe * 10) / 10;
    const ariaVal = Math.round(this._wipe);
    this.root.style?.setProperty?.('--h3ccmp-wipe', `${rounded}%`);
    if (this.divider.style) this.divider.style.left = `${rounded}%`;
    this.divider.setAttribute('aria-valuenow', String(ariaVal));
    this.divider.setAttribute('aria-valuetext', `${ariaVal}%`);
    const leftDisabled = this._wipe <= 0;
    const rightDisabled = this._wipe >= 100;
    if (this.wipeStepLeftButton && !leftDisabled) this.wipeStepLeftButton.disabled = false;
    if (this.wipeStepRightButton && !rightDisabled) this.wipeStepRightButton.disabled = false;
    const active = typeof document !== 'undefined' ? document.activeElement : null;
    if (leftDisabled && this.wipeStepLeftButton && active === this.wipeStepLeftButton) {
      (this.wipeStepRightButton ?? this.divider)?.focus?.();
    } else if (rightDisabled && this.wipeStepRightButton && active === this.wipeStepRightButton) {
      (this.wipeStepLeftButton ?? this.divider)?.focus?.();
    }
    if (this.wipeStepLeftButton) this.wipeStepLeftButton.disabled = leftDisabled;
    if (this.wipeStepRightButton) this.wipeStepRightButton.disabled = rightDisabled;
    for (const { pct, button } of this.wipePresetButtons ?? []) {
      button.setAttribute('aria-pressed', String(Math.abs(this._wipe - pct) < 0.05));
    }
  }

  _applyLayout() {
    this.root.dataset.layout = this._layout;
    const isWipe = this._layout === 'wipe';
    const isSide = this._layout === 'side-by-side';
    const isFlip = this._layout === 'flip';
    const inLead = this._leadInActive() && this._inLeadInPhase;
    this.divider.hidden = !isWipe || inLead;
    if (this.wipeGroup) this.wipeGroup.hidden = !isWipe;
    this.wipeButton.setAttribute('aria-pressed', String(isWipe));
    this.sideBySideButton.setAttribute('aria-pressed', String(isSide));
    if (this.flipButton) this.flipButton.setAttribute('aria-pressed', String(isFlip));
    if (isFlip) {
      if (inLead) {
        this.paneA.hidden = false;
        this.paneB.hidden = true;
      } else {
        this.paneA.hidden = this._flipSide !== 'a';
        this.paneB.hidden = this._flipSide !== 'b';
      }
    } else {
      this.paneA.hidden = false;
      this.paneB.hidden = false;
    }
    this._syncTags();
    this._syncLeadOverlay();
    this._viewportController?.syncLayout();
    this._syncErrorOverlays();
    this._scheduleSecondaryOverflowSync();
  }

  _syncTags() {
    const suffix = this._layout === 'flip' ? ' (F to flip)' : '';
    setText(this.tagA, `${this._labelA}${suffix}`);
    setText(this.tagB, `${this._labelB}${suffix}`);
  }

  _syncLeadOverlay() {
    const showLeadA = this._leadInActive() && this._inLeadInPhase;
    const showLeadB = showLeadA && this._layout === 'side-by-side';
    if (this.leadWrapA) this.leadWrapA.hidden = !showLeadA;
    if (this.leadWrapB) this.leadWrapB.hidden = !showLeadB;
    if (showLeadA) {
      const rem = Math.max(0, this._seamSec() - this._leadCursorSec);
      const tagText = `Lead-in: Clip ${this._leadIn.clipNumber} (−${rem.toFixed(2)}s to cut)`;
      setText(this.leadTagA, tagText);
      setText(this.leadTagB, tagText);
    }
  }

  _syncLeadInControls() {
    if (!this.leadInButton) return;
    const available = Boolean(this._leadIn?.available);
    this.leadInButton.disabled = !available;
    this.leadInButton.setAttribute('aria-pressed', String(this._leadInActive()));
    this.leadInButton.title = available
      ? formatLabelWithShortcut(
        `Play last ${(this._leadIn.durationSec ?? DEFAULT_LEAD_IN_SEC).toFixed(1)}s of Clip ${this._leadIn.clipNumber} into both takes across the cut`,
        'tcToggleLeadIn',
        this.shortcutPrefs ?? 'single',
      )
      : (this._leadIn?.reason || 'No preceding clip available for lead-in');
  }

  _syncLeadInSources() {
    const leadUrl = this._leadInActive() ? (this._leadIn.url || '') : '';
    const leadTime = this._leadInActive() ? this._leadTimeForCursor(this._leadCursorSec) : 0;
    const entries = [['leadVideoA', this.leadVideoA], ['leadVideoB', this.leadVideoB]];
    for (const [key, lv] of entries) {
      if (!lv) continue;
      const cur = lv.getAttribute('src') || '';
      if (leadUrl) {
        if (cur !== leadUrl) {
          this._mediaUrls[key] = leadUrl;
          this._clearMediaError(key);
          lv.src = leadUrl;
          try { lv.currentTime = leadTime; } catch {}
        }
      } else if (cur) {
        this._mediaUrls[key] = '';
        this._clearMediaError(key);
        const prevSuppress = this._suppressMediaErrors;
        this._suppressMediaErrors = true;
        try {
          try { lv.pause?.(); } catch {}
          try { lv.removeAttribute?.('src'); } catch {}
          try { lv.load?.(); } catch {}
        } finally {
          this._suppressMediaErrors = prevSuppress;
        }
      }
    }
    if (leadUrl) this._applyLeadInPlaybackRate();
  }

  _syncCandidatePickers() {
    if (!this.pickersGroup || !this.selectA || !this.selectB) return;
    const hasPickers = this._candidates.length >= 2;
    this.pickersGroup.hidden = !hasPickers;
    if (!hasPickers) return;
    const syncSelect = (selectEl, slot, selectedIdx) => {
      const sig = this._candidates.map((c, idx) => `${c.key ?? idx}:${describeCandidate(c, { compact: true, slot, index: idx })}`).join('|');
      if (selectEl._optionsSig !== sig) {
        selectEl._optionsSig = sig;
        const opts = this._candidates.map((c, idx) => {
          const opt = el('option', null, describeCandidate(c, { compact: true, slot, index: idx }));
          opt.value = String(idx);
          return opt;
        });
        selectEl.replaceChildren(...opts);
      }
      selectEl.value = String(clamp(selectedIdx, 0, this._candidates.length - 1));
    };
    syncSelect(this.selectA, 'a', this._indexA);
    syncSelect(this.selectB, 'b', this._indexB);
  }

  _applyAudio() {
    // Never allow both videos to be unmuted simultaneously.
    if (this._audioSource === 'mute') {
      this.videoA.muted = true;
      this.videoB.muted = true;
      if (this.leadVideoA) this.leadVideoA.muted = true;
      if (this.leadVideoB) this.leadVideoB.muted = true;
    } else if (this._leadInActive() && this._inLeadInPhase) {
      this.videoA.muted = true;
      this.videoB.muted = true;
      if (this.leadVideoA) this.leadVideoA.muted = false;
      if (this.leadVideoB) this.leadVideoB.muted = true;
    } else {
      if (this.leadVideoA) this.leadVideoA.muted = true;
      if (this.leadVideoB) this.leadVideoB.muted = true;
      this.videoA.muted = this._audioSource !== 'a';
      this.videoB.muted = this._audioSource !== 'b';
    }
    this.audioAButton.setAttribute('aria-pressed', String(this._audioSource === 'a'));
    this.audioBButton.setAttribute('aria-pressed', String(this._audioSource === 'b'));
    this.audioMuteButton.setAttribute('aria-pressed', String(this._audioSource === 'mute'));
  }

  // Synchronizes Take B to Take A (master clock), clamping to Take B's duration.
  // When `force` is false (during active playback), only seeks Take B if drift exceeds DRIFT_THRESHOLD_SEC (60ms).
  syncFollower({ force = false } = {}) {
    return this._syncFollower({ force });
  }

  _syncFollower({ force = false } = {}) {
    if (this._destroyed) return false;
    const masterTime = Number(this.videoA.currentTime) || 0;
    const durB = this.videoB.duration;
    const targetB = clampToDuration(masterTime, durB);
    const curB = Number(this.videoB.currentTime) || 0;
    const drift = Math.abs(curB - targetB);

    if (force || drift > DRIFT_THRESHOLD_SEC) {
      if ((this.videoB.readyState ?? 1) >= 1 || this.videoB.readyState === undefined) {
        this.videoB.currentTime = targetB;
      } else {
        this._pendingTimeB = targetB;
      }
      return true;
    }
    return false;
  }

  _leadInSpeed() {
    const raw = Number(this._leadIn?.speed);
    return Number.isFinite(raw) && raw > 0 ? raw : 1;
  }

  _leadInReverse() {
    return Boolean(this._leadIn?.reverse);
  }

  _leadTimeForCursor(virtualSec) {
    const speed = this._leadInSpeed();
    const cur = Math.max(0, Number(virtualSec) || 0);
    if (this._leadInReverse()) {
      return clamp(this._leadIn.endSec - cur * speed, this._leadIn.startSec, this._leadIn.endSec);
    }
    return clamp(this._leadIn.startSec + cur * speed, this._leadIn.startSec, this._leadIn.endSec);
  }

  _cursorForLeadTime(leadTime) {
    const speed = this._leadInSpeed();
    const t = Number(leadTime) || 0;
    if (this._leadInReverse()) {
      return clamp((this._leadIn.endSec - t) / speed, 0, this._seamSec());
    }
    return clamp((t - this._leadIn.startSec) / speed, 0, this._seamSec());
  }

  _applyLeadInPlaybackRate() {
    const rate = clampPlaybackRate((Number(this._playbackRate) || 1) * this._leadInSpeed());
    const preserve = this._leadIn?.pitchPreserve !== false;
    for (const lv of [this.leadVideoA, this.leadVideoB]) {
      if (!lv) continue;
      this._applyVideoRate(lv, rate);
      applyVideoPitchPreserve(lv, preserve);
    }
  }

  _stopLeadInPlayback() {
    if (this._leadReverseStepper) {
      this._leadReverseStepper.stop();
      this._leadReverseStepper = null;
    }
    this.leadVideoA?.pause?.();
    this.leadVideoB?.pause?.();
  }

  _startLeadInPlayback() {
    this._applyLeadInPlaybackRate();
    if (this._leadInReverse()) {
      if (this._leadReverseStepper) {
        this._leadReverseStepper.stop();
        this._leadReverseStepper = null;
      }
      this.leadVideoA?.pause?.();
      this.leadVideoB?.pause?.();
      const startAt = this._leadTimeForCursor(this._leadCursorSec);
      const stepper = createReverseVideoStepper(this.leadVideoA, {
        startSec: this._leadIn.startSec,
        endSec: this._leadIn.endSec,
        getRate: () => (Number(this._playbackRate) || 1) * this._leadInSpeed(),
        fps: this._leadIn.fps || COMPARE_FPS,
        loop: false,
        isActive: () => !this._destroyed && this._inLeadInPhase && this._leadInActive(),
        onFrame: (sec) => {
          if (this._layout === 'side-by-side' && this.leadVideoB) {
            try { this.leadVideoB.currentTime = sec; } catch {}
          }
          this._leadCursorSec = this._cursorForLeadTime(sec);
          this._syncLeadOverlay();
          this.renderColorGradeFrame({ refreshScopes: false });
          this._syncScrubber(this._leadCursorSec);
          this._onTimeChange?.(this.currentTime);
        },
        onEnded: () => {
          if (!this._destroyed && this._inLeadInPhase && this._leadInActive()) {
            this._enterTakePhaseFromLeadIn({ forcePlay: true });
          }
        },
      });
      this._leadReverseStepper = stepper;
      stepper.start(startAt);
      return null;
    }
    if (this._leadReverseStepper) {
      this._leadReverseStepper.stop();
      this._leadReverseStepper = null;
    }
    const pLead = this.leadVideoA?.play?.();
    if (this._layout === 'side-by-side') this.leadVideoB?.play?.()?.catch?.(() => {});
    else this.leadVideoB?.pause?.();
    return pLead;
  }

  _enterTakePhaseFromLeadIn({ forcePlay = false } = {}) {
    if (this._destroyed) return;
    const wasPlaying = forcePlay || !this.paused;
    this._inLeadInPhase = false;
    this._leadCursorSec = this._seamSec();
    this._stopLeadInPlayback();
    const entrySec = this._takeEntrySec();
    if ((this.videoA.readyState ?? 1) >= 1 || this.videoA.readyState === undefined) {
      this.videoA.currentTime = clampToDuration(entrySec, this.videoA.duration);
    } else {
      this._pendingTimeA = entrySec;
    }
    if ((this.videoB.readyState ?? 1) >= 1 || this.videoB.readyState === undefined) {
      this.videoB.currentTime = clampToDuration(entrySec, this.videoB.duration);
    } else {
      this._pendingTimeB = entrySec;
    }
    this._applyLayout();
    this._applyAudio();
    if (wasPlaying) {
      this.videoA.play?.()?.catch?.(() => {});
      this.videoB.play?.()?.catch?.(() => {});
      this._startSyncLoop();
      this._scopesDrawer?.notifyPlaybackState(true);
    } else {
      this._scopesDrawer?.notifyPlaybackState(false);
    }
    this._syncScrubber(this.virtualTime);
    this.renderColorGradeFrame({ refreshScopes: true });
    this._scopesDrawer?.sampleNow();
    this._onTimeChange?.(this.currentTime);
  }

  _startSyncLoop() {
    if (this._destroyed || this._rafId != null || typeof requestAnimationFrame !== 'function') return;
    const tick = () => {
      this._rafId = null;
      if (this._destroyed || this.paused || !this.root.isConnected) return;
      if (this._leadInActive() && this._inLeadInPhase) {
        if (this._leadReverseStepper?.isRunning?.()) return;
        const t = Number(this.leadVideoA.currentTime) || 0;
        if (this._layout === 'side-by-side' && this.leadVideoB) {
          const curB = Number(this.leadVideoB.currentTime) || 0;
          if (Math.abs(curB - t) > DRIFT_THRESHOLD_SEC) {
            try { this.leadVideoB.currentTime = t; } catch {}
          }
          if (!this._leadInReverse() && this.leadVideoB.paused) this.leadVideoB.play?.()?.catch?.(() => {});
        }
        if (this._leadInReverse()) {
          if (t <= this._leadIn.startSec + END_EPSILON_SEC) {
            this._enterTakePhaseFromLeadIn();
            if (!this.paused) this._rafId = requestAnimationFrame(tick);
            return;
          }
        } else if (t >= this._leadIn.endSec - END_EPSILON_SEC || this.leadVideoA.ended) {
          this._enterTakePhaseFromLeadIn();
          if (!this.paused) this._rafId = requestAnimationFrame(tick);
          return;
        }
        this._leadCursorSec = this._cursorForLeadTime(t);
        this._syncLeadOverlay();
        this.renderColorGradeFrame({ refreshScopes: false });
        this._syncScrubber(this._leadCursorSec);
        this._onTimeChange?.(this.currentTime);
        this._rafId = requestAnimationFrame(tick);
        return;
      }
      const masterTime = Number(this.videoA.currentTime) || 0;
      const durB = this.videoB.duration;
      const bPastEnd = Number.isFinite(durB) && durB >= 0 && masterTime >= durB;
      if (bPastEnd) {
        if (!this.videoB.paused) this.videoB.pause?.();
        if (Math.abs((Number(this.videoB.currentTime) || 0) - durB) > DRIFT_THRESHOLD_SEC) {
          this.videoB.currentTime = durB;
        }
      } else {
        this._syncFollower({ force: false });
        if (this.videoB.paused) this.videoB.play?.()?.catch?.(() => {});
      }
      const bounds = this._loopBoundsSec();
      if (bounds.isSubRange && this.virtualTime >= bounds.endSec - END_EPSILON_SEC) {
        if (this._loop) {
          this.seekVirtual(bounds.startSec);
        } else {
          this.pause();
          this.seekVirtual(bounds.endSec);
          return;
        }
      }
      this._syncScrubber(this.virtualTime);
      this.renderColorGradeFrame({ refreshScopes: false });
      this._onTimeChange?.(this.currentTime);
      this._rafId = requestAnimationFrame(tick);
    };
    this._rafId = requestAnimationFrame(tick);
  }

  _stopSyncLoop() {
    if (this._rafId != null && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(this._rafId);
    }
    this._rafId = null;
  }

  updateSources({
    srcA, srcB, labelA, labelB, canUseB, useBTitle,
    candidates, indexA, indexB, leadIn, range, dataset,
    colorGrade, leadInColorGrade, lookLut, preserveTime = true,
  } = {}) {
    if (this._destroyed) return;
    if (dataset) Object.assign(this.dataset, { view: 'compare', ...dataset });
    if (colorGrade !== undefined) {
      this._colorGrade = normalizeColorGrade(colorGrade);
      this._gradeController?.clearOverrides();
    }
    if (leadInColorGrade !== undefined) {
      this._leadInColorGrade = normalizeColorGrade(leadInColorGrade);
    }
    if (lookLut !== undefined) {
      this._lookLut = normalizeLookLut(lookLut);
      this._gradeController?.setLookLut(undefined);
    }
    if (labelA != null) this._labelA = labelA;
    if (labelB != null) this._labelB = labelB;
    if (labelA != null || labelB != null) this._syncTags();
    if (Array.isArray(candidates)) this._candidates = candidates.slice();
    if (Number.isInteger(indexA)) this._indexA = indexA;
    if (Number.isInteger(indexB)) this._indexB = indexB;
    if (leadIn !== undefined) {
      this._leadIn = leadIn && typeof leadIn === 'object'
        ? { ...leadIn }
        : { available: false, reason: 'No preceding clip available.' };
      if (!this._leadIn.available) {
        this._stopLeadInPlayback();
        this._leadInEnabled = false;
        this._inLeadInPhase = false;
      }
    }
    if (range !== undefined) {
      this._range = range && typeof range === 'object' ? { ...range } : null;
    }
    const prevSrcA = this.videoA.getAttribute('src') || '';
    const prevSrcB = this.videoB.getAttribute('src') || '';
    const hadLoadedSource = Boolean(prevSrcA || prevSrcB);
    const srcAChanged = Boolean(srcA && prevSrcA !== srcA);
    const srcBChanged = Boolean(srcB && prevSrcB !== srcB);
    const rawPrior = this._pendingTimeA != null
      ? this._pendingTimeA
      : Number(this.videoA.currentTime);
    const priorTime = Number.isFinite(rawPrior) && rawPrior > 0 ? rawPrior : 0;
    const shouldPreserve = Boolean(preserveTime) && hadLoadedSource && priorTime > 0;
    const shouldReset = !preserveTime && hadLoadedSource;
    const wasPlayingA = !this.paused;

    if (srcBChanged) {
      this._useBusy = false;
    }
    if (typeof canUseB === 'boolean') this._canUseB = canUseB;
    if (useBTitle != null) this._useBTitle = useBTitle;
    this._applyUseBButton();

    if (srcAChanged) {
      this._mediaUrls.videoA = srcA;
      this._clearMediaError('videoA');
      if (wasPlayingA) {
        this._stopSyncLoop();
        this._stopLeadInPlayback();
        this.videoA?.pause?.();
        if (!this.videoB.paused) this.videoB.pause?.();
      }
      if (shouldPreserve) {
        this._pendingTimeA = priorTime;
      } else {
        this._pendingTimeA = null;
        if (shouldReset && (this.videoA.readyState == null || this.videoA.readyState >= 1)) {
          this.videoA.currentTime = 0;
        }
      }
      this.videoA.src = srcA;
    } else if (shouldReset) {
      if (this.videoA.readyState == null || this.videoA.readyState >= 1) {
        this._pendingTimeA = null;
        this.videoA.currentTime = 0;
      } else {
        this._pendingTimeA = 0;
      }
    }

    if (srcBChanged) {
      this._mediaUrls.videoB = srcB;
      this._clearMediaError('videoB');
      if (shouldPreserve) {
        // When videoA is already loaded/playing without a pending seek, let onMetaB sync to live videoA.currentTime.
        this._pendingTimeB = this._pendingTimeA != null ? priorTime : null;
      } else {
        this._pendingTimeB = null;
        if (shouldReset && (this.videoB.readyState == null || this.videoB.readyState >= 1)) {
          this.videoB.currentTime = 0;
        }
      }
      this.videoB.src = srcB;
    } else if (shouldReset) {
      if (this.videoB.readyState == null || this.videoB.readyState >= 1) {
        this._pendingTimeB = null;
        this.videoB.currentTime = 0;
      } else {
        this._pendingTimeB = 0;
      }
    }

    this._syncCandidatePickers();
    this._syncLeadInControls();
    this._syncLeadInSources();
    this._applyLayout();
    this._applyAudio();
    this._syncPlayButton();
    if (srcAChanged && wasPlayingA) {
      this._scopesDrawer?.notifyPlaybackState(false);
      this._onStateChange?.();
    }
    this._syncScrubber(this._pendingTimeA != null ? this._pendingTimeA : this.virtualTime);
    this.renderColorGradeFrame({ refreshScopes: true });
    this._scopesDrawer?.sampleNow();
  }

  get layout() { return this._layout; }
  setLayout(layout) {
    const next = normalizeLayout(layout);
    if (this._layout === next) return;
    this._layout = next;
    if (!this.paused && this._inLeadInPhase && this._leadInActive()) {
      if (next === 'side-by-side' && this.leadVideoB) {
        try { this.leadVideoB.currentTime = Number(this.leadVideoA.currentTime) || this._leadTimeForCursor(this._leadCursorSec); } catch {}
        if (!this._leadInReverse()) {
          this._applyLeadInPlaybackRate();
          this.leadVideoB.play?.()?.catch?.(() => {});
        }
      } else {
        this.leadVideoB?.pause?.();
      }
    }
    this._applyLayout();
    this.renderColorGradeFrame({ refreshScopes: true });
    if (!this.paused) this._scopesDrawer?.notifyPlaybackState(true);
    this._scopesDrawer?.sampleNow();
    this._onLayoutChange?.(next);
  }

  get flipSide() { return this._flipSide; }
  setFlipSide(side) {
    const next = side === 'b' ? 'b' : 'a';
    this._flipSide = next;
    this._applyLayout();
    if (!this.paused) this._scopesDrawer?.notifyPlaybackState(true);
    this._scopesDrawer?.sampleNow();
  }

  flipAB() {
    if (this._layout !== 'flip') {
      this._layout = 'flip';
      this._flipSide = 'b';
      this._applyLayout();
      if (!this.paused) this._scopesDrawer?.notifyPlaybackState(true);
      this._scopesDrawer?.sampleNow();
      this._onLayoutChange?.('flip');
      return;
    }
    this._flipSide = this._flipSide === 'a' ? 'b' : 'a';
    this._applyLayout();
    if (!this.paused) this._scopesDrawer?.notifyPlaybackState(true);
    this._scopesDrawer?.sampleNow();
  }

  get candidates() { return this._candidates; }
  get indexA() { return this._indexA; }
  get indexB() { return this._indexB; }

  _resolveCandidateIndex(keyOrIndex) {
    if (typeof keyOrIndex === 'number' && Number.isInteger(keyOrIndex)) {
      return keyOrIndex >= 0 && keyOrIndex < this._candidates.length ? keyOrIndex : -1;
    }
    return this._candidates.findIndex((c) => c.key === keyOrIndex || c.take?.folder === keyOrIndex || c.take?.created === keyOrIndex);
  }

  _applyCandidateSelection(nextA, nextB) {
    if (this._destroyed) return;
    this._indexA = nextA;
    this._indexB = nextB;
    const candA = this._candidates[nextA] ?? null;
    const candB = this._candidates[nextB] ?? null;
    if (candA && candB) {
      const labelA = `A · ${describeCandidate(candA, { compact: true, index: nextA })}`;
      const labelB = `B · ${describeCandidate(candB, { compact: true, index: nextB })}`;
      const canUseB = !candB.isActive && candB.usable !== false;
      const useBTitle = candB.isActive
        ? 'Take B is already the active take'
        : candB.usable === false
          ? `Can’t be used: ${candB.why || 'incompatible take'}`
          : 'Promote Take B to be the active take';
      this.updateSources({
        srcA: candA.url,
        srcB: candB.url,
        labelA,
        labelB,
        canUseB,
        useBTitle,
        indexA: nextA,
        indexB: nextB,
        preserveTime: true,
      });
    } else {
      this._syncCandidatePickers();
    }
    this._onCandidatesChange?.({
      indexA: this._indexA,
      indexB: this._indexB,
      takeA: candA,
      takeB: candB,
    });
  }

  setTakeA(keyOrIndex) {
    const idx = this._resolveCandidateIndex(keyOrIndex);
    if (idx < 0 || idx === this._indexA) return;
    const nextB = (idx === this._indexB && this._candidates.length >= 2) ? this._indexA : this._indexB;
    this._applyCandidateSelection(idx, nextB);
  }

  setTakeB(keyOrIndex) {
    const idx = this._resolveCandidateIndex(keyOrIndex);
    if (idx < 0 || idx === this._indexB) return;
    const nextA = (idx === this._indexA && this._candidates.length >= 2) ? this._indexB : this._indexA;
    this._applyCandidateSelection(nextA, idx);
  }

  get leadIn() { return this._leadIn; }
  get leadInEnabled() { return this._leadInEnabled; }
  get inLeadInPhase() { return Boolean(this._leadInActive() && this._inLeadInPhase); }

  setLeadInConfig(leadIn) {
    if (this._destroyed) return;
    const wasInLeadIn = this._inLeadInPhase;
    this._leadIn = leadIn && typeof leadIn === 'object'
      ? { ...leadIn }
      : { available: false, reason: 'No preceding clip available.' };
    if (!this._leadIn.available) {
      this._stopLeadInPlayback();
      this._leadInEnabled = false;
      this._inLeadInPhase = false;
    }
    this._syncLeadInControls();
    this._syncLeadInSources();
    this._applyLayout();
    this._applyAudio();
    this._syncScrubber(this.virtualTime);
    if (wasInLeadIn && !this._inLeadInPhase) {
      this._scopesDrawer?.notifyPlaybackState(!this.paused);
      this._scopesDrawer?.sampleNow();
    }
  }

  setLeadIn(enabled) {
    if (this._destroyed) return;
    const next = Boolean(enabled && this._leadIn?.available);
    if (next === this._leadInEnabled) return;
    const wasPlaying = !this.paused;
    this.pause();
    this._leadInEnabled = next;
    this._syncLeadInControls();
    this._syncLeadInSources();
    this.seekVirtual(0);
    if (wasPlaying) this.play();
    this._onLeadInChange?.(next);
  }

  toggleLeadIn() {
    if (!this._leadIn?.available) return;
    this.setLeadIn(!this._leadInEnabled);
  }

  get range() { return this._range; }
  setRange(range) {
    if (this._destroyed) return;
    this._range = range && typeof range === 'object' ? { ...range } : null;
    this._syncScrubber(this.virtualTime);
  }

  get wipe() { return this._wipe; }
  setWipe(percent) {
    const next = clamp(percent, 0, 100);
    if (next === this._wipe) return;
    this._wipe = next;
    this._applyWipe();
    this._onWipeChange?.(next);
  }

  get swapped() { return this._swapped; }
  toggleSwap(force = undefined) {
    const next = typeof force === 'boolean' ? force : !this._swapped;
    if (next === this._swapped) return;
    this._swapped = next;
    this._applyPaneSides();
    if (!this.paused) this._scopesDrawer?.notifyPlaybackState(true);
    this._scopesDrawer?.sampleNow();
    this._onSwapChange?.(next);
  }

  get audioSource() { return this._audioSource; }
  setAudioSource(source) {
    const next = ['a', 'b', 'mute'].includes(source) ? source : 'a';
    this._audioSource = next;
    this._applyAudio();
    this._onAudioChange?.(next);
  }

  // Media adapter interface compatible with StageTransport and Studio
  get paused() {
    if (this._leadInActive() && this._inLeadInPhase) {
      if (this._leadReverseStepper?.isRunning?.()) return false;
      return this.leadVideoA ? Boolean(this.leadVideoA.paused) : true;
    }
    return this.videoA ? Boolean(this.videoA.paused) : true;
  }

  get duration() {
    return this.videoA?.duration ?? NaN;
  }

  get virtualTime() {
    if (!this._leadInActive()) return Number(this.videoA?.currentTime) || 0;
    if (this._inLeadInPhase) return clamp(this._leadCursorSec, 0, this._seamSec());
    const takeTime = Number(this.videoA?.currentTime) || 0;
    return this._seamSec() + Math.max(0, takeTime - this._takeEntrySec());
  }

  get currentTime() {
    if (this._leadInActive() && this._inLeadInPhase) {
      return this._takeEntrySec();
    }
    return Number(this.videoA?.currentTime) || 0;
  }

  set currentTime(value) {
    this.seek(value);
  }

  get playbackRate() {
    return this._playbackRate;
  }

  set playbackRate(rate) {
    const next = Number.isFinite(rate) && rate > 0 ? rate : 1;
    this._playbackRate = next;
    this._applyVideoRate(this.videoA, next);
    this._applyVideoRate(this.videoB, next);
    this._applyLeadInPlaybackRate();
  }

  get loop() {
    return this._loop;
  }

  set loop(value) {
    this._loop = Boolean(value);
    // Keep videoA.loop false so `ended` fires and loops both videos together cleanly.
    if (this.videoA) this.videoA.loop = false;
    if (this.videoB) this.videoB.loop = false;
  }

  seekVirtual(virtualTime, { fromScrubber = false } = {}) {
    if (this._destroyed) return;
    if (!this._leadInActive()) {
      this.seek(virtualTime, { fromScrubber });
      return;
    }
    if (!fromScrubber) this._lastScrubSeekTime = null;
    const total = this._scrubberDuration();
    const target = total > 0 ? clamp(virtualTime, 0, total) : Math.max(0, Number(virtualTime) || 0);
    const seam = this._seamSec();
    const entrySec = this._takeEntrySec();
    const wasPlaying = !this.paused;

    if (target < seam - 1e-5) {
      this._inLeadInPhase = true;
      this._leadCursorSec = target;
      const leadTime = this._leadTimeForCursor(target);
      if (!wasPlaying) this._stopLeadInPlayback();
      this.videoA?.pause?.();
      this.videoB?.pause?.();
      if ((this.videoA.readyState ?? 1) >= 1 || this.videoA.readyState === undefined) {
        this._pendingTimeA = null;
        this.videoA.currentTime = clampToDuration(entrySec, this.videoA.duration);
      } else {
        this._pendingTimeA = entrySec;
      }
      if ((this.videoB.readyState ?? 1) >= 1 || this.videoB.readyState === undefined) {
        this._pendingTimeB = null;
        this.videoB.currentTime = clampToDuration(entrySec, this.videoB.duration);
      } else {
        this._pendingTimeB = entrySec;
      }
      if (this.leadVideoA) try { this.leadVideoA.currentTime = leadTime; } catch {}
      if (this.leadVideoB) try { this.leadVideoB.currentTime = leadTime; } catch {}
      this._applyLeadInPlaybackRate();
      this._applyLayout();
      this._applyAudio();
      if (wasPlaying) {
        this._startLeadInPlayback();
        this._scopesDrawer?.notifyPlaybackState(true);
      }
      this._syncScrubber(target, { fromScrubber });
      this._scopesDrawer?.sampleNow();
      this._onTimeChange?.(this.currentTime);
      return;
    }

    this._inLeadInPhase = false;
    this._leadCursorSec = seam;
    this._stopLeadInPlayback();
    const takeSec = entrySec + Math.max(0, target - seam);
    this._applyLayout();
    this._applyAudio();
    this.seek(takeSec, { fromScrubber });
    if (wasPlaying) {
      this.videoA?.play?.()?.catch?.(() => {});
      this.videoB?.play?.()?.catch?.(() => {});
      this._scopesDrawer?.notifyPlaybackState(true);
    }
  }

  seek(time, { fromScrubber = false } = {}) {
    if (this._destroyed) return;
    if (!fromScrubber) this._lastScrubSeekTime = null;
    if (this._leadInActive() && this._inLeadInPhase) {
      this._inLeadInPhase = false;
      this._stopLeadInPlayback();
      this._applyLayout();
      this._applyAudio();
    }
    const safe = Number.isFinite(time) ? Math.max(0, time) : 0;
    const targetA = clampToDuration(safe, this.videoA.duration);
    const targetB = clampToDuration(targetA, this.videoB.duration);

    if ((this.videoA.readyState ?? 1) >= 1 || this.videoA.readyState === undefined) {
      this._pendingTimeA = null;
      this.videoA.currentTime = targetA;
    } else {
      this._pendingTimeA = targetA;
    }

    if ((this.videoB.readyState ?? 1) >= 1 || this.videoB.readyState === undefined) {
      this._pendingTimeB = null;
      this.videoB.currentTime = targetB;
    } else {
      this._pendingTimeB = targetB;
    }

    const scrubPos = this._leadInActive()
      ? this._seamSec() + Math.max(0, targetA - this._takeEntrySec())
      : targetA;
    this._syncScrubber(scrubPos, { fromScrubber });
    this._scopesDrawer?.sampleNow();
    this._onTimeChange?.(targetA);
  }

  togglePlayback() {
    if (this._destroyed) return Promise.resolve();
    if (!this.paused) {
      this.pause();
      return Promise.resolve();
    }
    return this.play().catch(() => {});
  }

  stepFrames(delta = 1) {
    if (this._destroyed) return;
    const n = Number(delta);
    if (!Number.isFinite(n) || n === 0) return;
    const dur = this._scrubberDuration();
    if (!(dur > 0)) return;
    this._onStep?.(n);
    if (!this.paused) this.pause();
    const base = this._leadInActive()
      ? this.virtualTime
      : (this._pendingTimeA != null ? this._pendingTimeA : this.currentTime);
    const raw = Math.max(0, base + (n / COMPARE_FPS));
    const target = clamp(raw, 0, dur);
    this.seekVirtual(target);
  }

  play() {
    if (this._destroyed) return Promise.resolve();
    this._applyVideoRate(this.videoA, this._playbackRate);
    this._applyVideoRate(this.videoB, this._playbackRate);
    this._applyLeadInPlaybackRate();

    const bounds = this._loopBoundsSec();
    if (bounds.isSubRange && (this.virtualTime >= bounds.endSec - END_EPSILON_SEC || this.virtualTime < bounds.startSec - END_EPSILON_SEC)) {
      this.seekVirtual(bounds.startSec);
    }

    if (this._leadInActive() && this._inLeadInPhase) {
      this.videoA?.pause?.();
      this.videoB?.pause?.();
      const leadTime = this._leadTimeForCursor(this._leadCursorSec);
      if (this.leadVideoA) try { this.leadVideoA.currentTime = leadTime; } catch {}
      if (this.leadVideoB) try { this.leadVideoB.currentTime = leadTime; } catch {}
      this._applyLayout();
      this._applyAudio();
      const pLead = this._startLeadInPlayback();
      if (!this._leadInReverse()) this._startSyncLoop();
      this._syncPlayButton();
      this._scopesDrawer?.notifyPlaybackState(true);
      this._onStateChange?.();
      if (pLead && typeof pLead.then === 'function') {
        return Promise.resolve(pLead).catch(() => {
          if (this._destroyed) return;
          this._stopSyncLoop();
          this.leadVideoB?.pause?.();
          this._syncPlayButton();
          this._scopesDrawer?.notifyPlaybackState(false);
          this._onStateChange?.();
        });
      }
      return Promise.resolve();
    }

    this._applyAudio();
    this._syncFollower({ force: true });
    const masterTime = Number(this.videoA.currentTime) || 0;
    const durB = this.videoB.duration;
    const pA = this.videoA.play?.();
    if (!(Number.isFinite(durB) && durB >= 0 && masterTime >= durB)) {
      this.videoB.play?.()?.catch?.(() => {});
    }
    this._startSyncLoop();
    this._syncPlayButton();
    this._scopesDrawer?.notifyPlaybackState(true);
    this._onStateChange?.();
    if (pA && typeof pA.then === 'function') {
      return Promise.resolve(pA).catch(() => {
        if (this._destroyed) return;
        this._stopSyncLoop();
        if (!this.videoB.paused) this.videoB.pause?.();
        this._syncPlayButton();
        this._scopesDrawer?.notifyPlaybackState(false);
        this._onStateChange?.();
      });
    }
    return Promise.resolve();
  }

  pause() {
    if (this._destroyed) return;
    this._stopSyncLoop();
    this._stopLeadInPlayback();
    this.videoA?.pause?.();
    this.videoB?.pause?.();
    if (!this._inLeadInPhase) this._syncFollower({ force: true });
    this._syncPlayButton();
    this._scopesDrawer?.notifyPlaybackState(false);
    this._scopesDrawer?.sampleNow();
    this._onStateChange?.();
  }

  get scopesOpen() { return Boolean(this._scopesDrawer?.open); }
  get scopesDrawer() { return this._scopesDrawer ?? null; }

  setScopesOpen(open) {
    this._scopesDrawer?.setOpen(Boolean(open));
  }

  toggleScopes() {
    return this._scopesDrawer?.toggle() ?? false;
  }

  _syncScopesButton() {
    if (!this.scopesButton) return;
    const open = Boolean(this._scopesDrawer?.open);
    this.scopesButton.setAttribute('aria-pressed', String(open));
    this.scopesButton.setAttribute('aria-label', 'Video scopes');
    this.scopesButton.title = open ? 'Hide live video scopes' : 'Show live video scopes';
  }

  _getScopeSources(selectedSource = 'both') {
    if (this._destroyed) return [];
    const inLead = this._leadInActive() && this._inLeadInPhase;
    const gradedA = this._gradeController?.getActiveCanvas('a') ?? null;
    const gradedB = this._gradeController?.getActiveCanvas('b') ?? null;
    if (inLead) {
      const leadLabel = this._leadIn?.label || 'Lead-in';
      const leadA = { id: 'lead-a', slot: 'a', label: leadLabel, video: gradedA || this.leadVideoA };
      const hasLeadB = Boolean(this.leadVideoB?.getAttribute?.('src'));
      if (selectedSource === 'b' && hasLeadB) {
        return [{ id: 'lead-b', slot: 'b', label: leadLabel, video: gradedB || this.leadVideoB }];
      }
      if (selectedSource === 'both' && this._layout === 'side-by-side' && hasLeadB) {
        const leadB = { id: 'lead-b', slot: 'b', label: leadLabel, video: gradedB || this.leadVideoB };
        return this._swapped ? [leadB, leadA] : [leadA, leadB];
      }
      return [leadA];
    }
    const srcA = { id: 'a', slot: 'a', label: this._labelA, video: gradedA || this.videoA };
    const srcB = { id: 'b', slot: 'b', label: this._labelB, video: gradedB || this.videoB };
    if (selectedSource === 'a') return [srcA];
    if (selectedSource === 'b') return [srcB];
    if (this._layout === 'flip') {
      return [this._flipSide === 'b' ? srcB : srcA];
    }
    return this._swapped ? [srcB, srcA] : [srcA, srcB];
  }

  // -------------------------------------------------------------------------
  // Real-time per-pane WebGL2 primary color grading & 3D LUT preview
  // -------------------------------------------------------------------------

  get webgl2GradingAvailable() {
    return Boolean(this._gradeController?.webgl2Available);
  }

  get colorGradeStatus() {
    return this._gradeController?.status ?? { fallbackActive: false, lutErrors: [], warnings: [], message: '' };
  }

  _applyColorGradeStatus(status) {
    const msg = status?.message || '';
    if (this._gradeWarningBanner) {
      setText(this._gradeWarningBanner, msg);
      this._gradeWarningBanner.hidden = !msg;
    }
    this._onColorGradeStatus?.(status);
  }

  setSegmentGrade(boxId, grade) {
    if (!boxId || this._destroyed) return;
    this._gradeController?.setSegmentGrade(boxId, grade);
    this.renderColorGradeFrame();
  }

  setLookLut(lookLut) {
    if (this._destroyed) return;
    this._gradeController?.setLookLut(lookLut);
    this.renderColorGradeFrame();
  }

  clearGradeOverrides() {
    if (this._destroyed) return;
    this._gradeController?.clearOverrides();
    this.renderColorGradeFrame();
  }

  invalidateLutCache() {
    if (this._destroyed) return;
    this._gradeController?.invalidateLutCache();
    this.renderColorGradeFrame();
  }

  setGradeBypass(bypass) {
    if (this._destroyed) return;
    this._gradeBypass = Boolean(bypass);
    this._gradeController?.setBypass(this._gradeBypass);
    this.renderColorGradeFrame();
  }

  setParsedLut(lutName, parsedLut) {
    if (!lutName || this._destroyed) return;
    this._gradeController?.setParsedLut(lutName, parsedLut);
    this.renderColorGradeFrame();
  }

  _effectiveCompareGrade({ inLead = false } = {}) {
    if (inLead) {
      const leadBoxId = this._leadIn?.boxId ?? null;
      const baseLead = this._leadInColorGrade ?? normalizeColorGrade(this._leadIn?.colorGrade) ?? null;
      return this._gradeController ? this._gradeController.resolveGrade(leadBoxId, baseLead) : baseLead;
    }
    const isBridge = this.dataset?.bridge === '1';
    if (isBridge) return null;
    const boxId = this.dataset?.box || null;
    return this._gradeController ? this._gradeController.resolveGrade(boxId, this._colorGrade) : this._colorGrade;
  }

  _effectiveLookLut() {
    return this._gradeController ? this._gradeController.resolveLookLut(this._lookLut) : this._lookLut;
  }

  renderColorGradeFrame({ refreshScopes = true } = {}) {
    if (this._destroyed || !this._gradeController) return;
    this._gradeController.setBypass(this._gradeBypass);
    const inLead = this._leadInActive() && this._inLeadInPhase;
    const grade = this._effectiveCompareGrade({ inLead });
    const lookLut = this._effectiveLookLut();

    const activeVideoA = inLead ? this.leadVideoA : this.videoA;
    const standbyVideosA = inLead ? [this.videoA] : [this.leadVideoA];

    const hasLeadB = Boolean(this.leadVideoB?.getAttribute?.('src'));
    const useLeadB = inLead && this._layout === 'side-by-side' && hasLeadB;
    const activeVideoB = inLead ? (useLeadB ? this.leadVideoB : null) : this.videoB;
    const standbyVideosB = inLead
      ? (useLeadB ? [this.videoB] : [this.videoB, this.leadVideoB])
      : [this.leadVideoB];

    const resA = this._gradeController.renderPane('a', activeVideoA, {
      grade,
      lookLut,
      standbyVideos: standbyVideosA,
    });
    const resB = this._gradeController.renderPane('b', activeVideoB, {
      grade,
      lookLut,
      standbyVideos: standbyVideosB,
    });
    this._gradeController.updateStatus([resA, resB]);
    if (refreshScopes && this._scopesDrawer?.open) this._scopesDrawer.sampleNow();
  }

  get viewerZoom() { return this._viewportController?.viewerZoom ?? 'fit'; }
  get viewerGuide() { return this._viewportController?.viewerGuide ?? 'off'; }
  get panX() { return this._viewportController?.panX ?? 0; }
  get panY() { return this._viewportController?.panY ?? 0; }

  getGuideRect() {
    return this._viewportController?.getGuideRect() ?? {left: 0, top: 0, width: 0, height: 0};
  }

  setViewerZoom(zoom, opts) {
    this._viewportController?.setViewerZoom(zoom, opts);
  }

  resetViewerZoom(opts) {
    return this._viewportController?.resetViewerZoom(opts) ?? false;
  }

  setViewerGuide(guide, opts) {
    this._viewportController?.setViewerGuide(guide, opts);
  }

  syncViewerLayout() {
    this._viewportController?.syncLayout();
  }

  // Releases all <video> elements so Windows never holds file locks during take move/delete.
  release() {
    this._viewportController?.cancelPanDrag();
    this._viewportController?.clearStageClickSuppression();
    this._stopSyncLoop();
    this._stopLeadInPlayback();
    this._pendingTimeA = null;
    this._pendingTimeB = null;
    if (this._mediaUrls) {
      this._mediaUrls.videoA = '';
      this._mediaUrls.videoB = '';
      this._mediaUrls.leadVideoA = '';
      this._mediaUrls.leadVideoB = '';
    }
    this._clearAllMediaErrors();
    const prevSuppress = this._suppressMediaErrors;
    this._suppressMediaErrors = true;
    try {
      for (const video of [this.videoA, this.videoB, this.leadVideoA, this.leadVideoB]) {
        if (!video) continue;
        try { video.pause?.(); } catch {}
        try { video.removeAttribute?.('src'); } catch {}
        try { video.load?.(); } catch {}
      }
    } finally {
      this._suppressMediaErrors = prevSuppress;
    }
    this._syncPlayButton();
    this._scopesDrawer?.notifyPlaybackState(false);
    this._scopesDrawer?.clear();
  }

  destroy() {
    if (this._destroyed) return;
    this._destroyed = true;
    this._scopesDrawer?.destroy();
    this._scopesDrawer = null;
    this._scrubbing = false;
    this._scrubPointerId = null;
    this._lastScrubSeekTime = null;
    this._suppressStageClickUntil = 0;
    if (this._overflowRafId != null && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(this._overflowRafId);
    }
    this._overflowRafId = null;
    if (this._overflowObserver) {
      try { this._overflowObserver.disconnect(); } catch {}
      this._overflowObserver = null;
    }
    this.release();
    if (this.selectA && this._onSelectAChange) this.selectA.removeEventListener('change', this._onSelectAChange);
    if (this.selectB && this._onSelectBChange) this.selectB.removeEventListener('change', this._onSelectBChange);
    for (const [node, type, fn] of this._listeners ?? []) {
      node?.removeEventListener?.(type, fn);
    }
    for (const [node, type, fn] of this._dividerListeners ?? []) {
      node?.removeEventListener?.(type, fn);
    }
    for (const [node, type, fn] of this._scrubberListeners ?? []) {
      node?.removeEventListener?.(type, fn);
    }
    for (const [node, type, fn, opts] of this._overflowListeners ?? []) {
      node?.removeEventListener?.(type, fn, opts);
    }
    this._listeners = [];
    this._dividerListeners = [];
    this._scrubberListeners = [];
    this._overflowListeners = [];
    this._gradeController?.destroy();
    this._gradeController = null;
    this._gradeRendererA = null;
    this._gradeRendererB = null;
    this._viewportController?.destroy();
    this._viewportController = null;
  }
}
