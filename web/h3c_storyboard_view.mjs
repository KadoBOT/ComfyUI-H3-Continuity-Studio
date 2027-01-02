// Top-level Storyboard view mode for H3 Continuity Studio.
// Renders a responsive multi-column grid of shot cards grouped by scene chapters,
// reusing buildContinuitySheetModel for thumbnails, timecodes, cast, and health,
// while supporting drag-and-drop & keyboard reordering, inline prompt/join editing,
// Add/Duplicate/Delete actions, inline <video> preview, and Studio Inspector sync.
// Zero-dependency ES module safe in browsers and Node fake_dom tests.

import * as model from './h3c_timeline_model.mjs?v=95f0aca13ff0';
import * as tracks from './h3c_tracks.mjs?v=9ff01949afc2';
import * as videoLayers from './h3c_layers.mjs?v=95f0aca13ff0';
import {
  buildContinuitySheetModel,
  sanitizeReportImageSrc,
} from './h3c_continuity_sheet.mjs?v=90b045a48eca';
import {
  applyVideoPitchPreserve,
  clampPlaybackRate,
  createReverseVideoStepper,
} from './h3c_partial_video.mjs?v=c98d1555ac8b';
import { openConfirmDialog } from './h3c_confirm_dialog.mjs?v=5497b187c813';
import { PROMPT_MODE_LABELS } from './h3c_copy.mjs?v=57ebc74834cd';
import { canGenerativeExtend } from './h3c_generative_extend.mjs?v=9916f6d464db';
import { formatExtendButtonTooltip, formatPendingExtendBadge } from './h3c_extend_dialog.mjs?v=488e2808313e';
import { decorateIcon, icon } from './h3c_icons.mjs?v=16b364896c84';
import { ensureThemeStyle } from './h3c_theme.mjs?v=51de5e61ad5a';

export const STYLE_ID = 'h3c-storyboard-view-style';

const FILTER_OPTIONS = [
  ['all', 'All'],
  ['flagged', 'Flagged'],
  ['unrendered', 'Unrendered'],
  ['disabled', 'Disabled'],
];

const MOBILE_QUERY = '(max-width:600px), (max-width:1100px) and (max-height:500px)';

const JOIN_OPTIONS = [
  ['continue', 'Continue'],
  ['cut', 'Cut'],
  ['new_scene', 'New Scene'],
];

const CSS = `
.h3csb-root {
  position: relative;
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  background: var(--h3c-bg, #14171f);
  color: var(--h3b-text, #dfe3ea);
  font-family: inherit;
  overflow: hidden;
}
.h3csb-header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px 14px;
  padding: 10px 16px;
  border-bottom: 1px solid var(--h3b-line, #3a414d);
  background: #181c25;
  flex: 0 0 auto;
}
.h3csb-header-left {
  display: flex;
  align-items: center;
  gap: 8px 10px;
  flex-wrap: wrap;
  min-width: 0;
}
.h3csb-back-btn {
  display: none;
  align-items: center;
  gap: 5px;
  min-height: 30px;
  padding: 4px 10px;
  border-radius: 999px;
  border: 1px solid #3a465c;
  background: #222938;
  color: #e2ecff;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  white-space: nowrap;
}
.h3csb-back-btn:hover {
  background: #2c374c;
  border-color: #6b8fd0;
  color: #ffffff;
}
.h3csb-back-btn:focus-visible {
  outline: 2px solid #8fbcff;
  outline-offset: 1px;
}
.h3csb-back-btn svg {
  width: 14px;
  height: 14px;
  flex-shrink: 0;
}
@media (max-width:600px), (max-width:1100px) and (max-height:500px) {
  .h3csb-back-btn:not([hidden]) {
    display: inline-flex;
  }
}
.h3csb-title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: #eef2f8;
  letter-spacing: 0.01em;
}
.h3csb-summary {
  font-size: 12px;
  color: var(--h3b-muted, #aab1bd);
}
.h3csb-header-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.h3csb-filters {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding: 2px;
  border-radius: 6px;
  background: #12151c;
  border: 1px solid #2c313c;
}
.h3csb-filter-btn {
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: var(--h3b-muted, #aab1bd);
  font-size: 12px;
  font-weight: 500;
  padding: 4px 10px;
  min-height: 26px;
  cursor: pointer;
}
.h3csb-filter-btn:hover {
  color: #eef2f8;
  background: rgba(255, 255, 255, 0.06);
}
.h3csb-filter-btn[aria-pressed="true"] {
  background: var(--h3b-pressed, #2a3a55);
  color: #e3edff;
}
.h3csb-color-filters {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
}
.h3csb-color-filters[hidden] {
  display: none;
}
.h3csb-color-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 26px;
  padding: 3px 9px;
  border-radius: 999px;
  border: 1px solid color-mix(in srgb, var(--h3c-clip-color, #4EA1F3) 45%, #2c313c);
  background: color-mix(in srgb, var(--h3c-clip-color, #4EA1F3) 14%, #151923);
  color: #dfe6f2;
  font-size: 11.5px;
  font-weight: 500;
  cursor: pointer;
  white-space: nowrap;
}
.h3csb-color-chip:hover {
  background: color-mix(in srgb, var(--h3c-clip-color, #4EA1F3) 24%, #181d28);
  border-color: var(--h3c-clip-color, #4EA1F3);
  color: #ffffff;
}
.h3csb-color-chip[aria-pressed="true"] {
  background: color-mix(in srgb, var(--h3c-clip-color, #4EA1F3) 32%, #1d2535);
  border-color: var(--h3c-clip-color, #4EA1F3);
  color: #ffffff;
  box-shadow: 0 0 0 1px color-mix(in srgb, var(--h3c-clip-color, #4EA1F3) 55%, transparent);
}
.h3csb-color-chip:focus-visible {
  outline: 2px solid #8fbcff;
  outline-offset: 1px;
}
.h3csb-color-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--h3c-clip-color, #4EA1F3);
  flex-shrink: 0;
}
.h3csb-color-clear {
  border: 0;
  background: transparent;
  color: #8fbcff;
  font-size: 11.5px;
  font-weight: 500;
  padding: 3px 6px;
  min-height: 26px;
  border-radius: 4px;
  cursor: pointer;
}
.h3csb-color-clear:hover {
  text-decoration: underline;
  color: #bfd9ff;
}
.h3csb-color-clear:focus-visible {
  outline: 2px solid #8fbcff;
  outline-offset: 1px;
}
.h3csb-color-trigger {
  width: 20px;
  height: 20px;
  padding: 0;
  border: 1px solid transparent;
  border-radius: 999px;
  background: transparent;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  flex-shrink: 0;
  transition: background 0.12s ease, border-color 0.12s ease;
}
.h3csb-color-trigger::before {
  content: "";
  width: 11px;
  height: 11px;
  border-radius: 999px;
  border: 1.5px dashed #6b768c;
  background: rgba(255, 255, 255, 0.04);
  box-sizing: border-box;
  forced-color-adjust: none;
}
.h3csb-color-trigger.has-color::before {
  border: 1px solid rgba(255, 255, 255, 0.45);
  background: var(--h3c-clip-color, #4EA1F3);
}
.h3csb-color-trigger:hover:not(:disabled) {
  background: rgba(255, 255, 255, 0.1);
  border-color: rgba(255, 255, 255, 0.22);
}
.h3csb-color-trigger:focus-visible {
  outline: 2px solid #8fbcff;
  outline-offset: 1px;
}
.h3csb-color-trigger:disabled {
  opacity: 0.5;
  cursor: default;
}
.h3csb-color-popover {
  position: absolute;
  z-index: 40;
  width: 232px;
  padding: 10px 11px;
  border-radius: 8px;
  border: 1px solid #3c465c;
  background: #202532;
  box-shadow: 0 10px 28px rgba(0, 0, 0, 0.52);
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.h3csb-color-popover-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.h3csb-color-popover-title {
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.03em;
  color: #dfe6f2;
}
.h3csb-color-popover-clear {
  border: 0;
  background: transparent;
  color: #8fbcff;
  font-size: 11px;
  font-weight: 500;
  padding: 2px 5px;
  border-radius: 4px;
  cursor: pointer;
}
.h3csb-color-popover-clear:hover:not(:disabled) {
  text-decoration: underline;
  color: #c5ddff;
}
.h3csb-color-popover-clear:disabled {
  opacity: 0.42;
  cursor: default;
}
.h3csb-color-popover-clear:focus-visible {
  outline: 2px solid #8fbcff;
  outline-offset: 1px;
}
.h3csb-color-popover-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 4px;
  flex-wrap: wrap;
}
.h3csb-color-swatch {
  width: 22px;
  height: 22px;
  padding: 0;
  border: 2px solid transparent;
  border-radius: 999px;
  background: transparent;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}
.h3csb-color-swatch::before {
  content: "";
  width: 14px;
  height: 14px;
  border-radius: 999px;
  background: var(--swatch-color, #4EA1F3);
  border: 1px solid rgba(0, 0, 0, 0.45);
  forced-color-adjust: none;
}
.h3csb-color-swatch:hover:not(:disabled) {
  border-color: rgba(255, 255, 255, 0.45);
}
.h3csb-color-swatch[aria-pressed="true"] {
  border-color: #ffffff;
  background: rgba(255, 255, 255, 0.14);
}
.h3csb-color-swatch:focus-visible {
  outline: 2px solid #8fbcff;
  outline-offset: 1px;
}
.h3csb-color-swatch:disabled {
  opacity: 0.45;
  cursor: default;
}
.h3csb-lock-banner {
  padding: 8px 16px;
  font-size: 12px;
  color: #ffd9a8;
  background: rgba(160, 102, 24, 0.22);
  border-bottom: 1px solid rgba(235, 168, 72, 0.35);
  flex: 0 0 auto;
}
.h3csb-body {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  overflow-x: hidden;
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 22px;
}
.h3csb-empty {
  margin: 40px auto;
  max-width: 440px;
  text-align: center;
  padding: 24px 20px;
  border-radius: 10px;
  border: 1px dashed var(--h3b-line, #3a414d);
  background: rgba(255, 255, 255, 0.02);
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
}
.h3csb-empty-title {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: #eef2f8;
}
.h3csb-empty-text {
  margin: 0;
  font-size: 12px;
  line-height: 1.5;
  color: var(--h3b-muted, #aab1bd);
}
.h3csb-scene {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.h3csb-scene-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding-bottom: 6px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
}
.h3csb-scene-title {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
  color: #d6e5ff;
  letter-spacing: 0.02em;
}
.h3csb-scene-meta {
  font-size: 11px;
  color: var(--h3b-muted, #aab1bd);
  font-variant-numeric: tabular-nums;
}
.h3csb-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 300px), 1fr));
  gap: 14px;
  align-items: stretch;
}
.h3csb-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 10px;
  border-radius: 9px;
  background: #1b202b;
  border: 1px solid #303746;
  transition: border-color 0.14s ease, box-shadow 0.14s ease, opacity 0.14s ease;
  min-width: 0;
  position: relative;
  overflow: hidden;
}
.h3csb-card[data-clip-color] {
  padding-top: 12px;
}
.h3csb-card[data-clip-color]::before {
  content: "";
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  height: 3px;
  background: var(--h3c-clip-color);
  pointer-events: none;
}
.h3csb-card:hover {
  border-color: #4b566c;
}
.h3csb-card.is-selected {
  border-color: var(--h3c-state-active-border, #5b84c9);
  box-shadow: 0 0 0 1px var(--h3c-state-active-border, #5b84c9), 0 4px 18px rgba(15, 25, 45, 0.45);
  background: #1f2635;
}
.h3csb-card.is-flagged:not(.is-selected) {
  border-color: rgba(232, 134, 88, 0.6);
}
.h3csb-card.is-disabled {
  opacity: 0.62;
  border-style: dashed;
}
.h3csb-card.is-disabled:not(.is-selected) {
  background: var(--h3c-surface-low, #171b24);
  border-color: var(--h3c-border-control, #6b768c);
}
.h3csb-card.is-disabled:hover {
  opacity: 0.82;
}
.h3csb-card.is-disabled .h3csb-thumb img {
  filter: grayscale(0.78) brightness(0.58);
}
.h3csb-card.is-dragging {
  opacity: 0.45;
}
.h3csb-card.is-drop-target {
  outline: 2px dashed #8fbcff;
  outline-offset: 2px;
}
.h3csb-card-header {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}
.h3csb-card-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  flex-wrap: wrap;
}
.h3csb-card-id {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
  min-width: 0;
}
.h3csb-card-badges {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
  flex-shrink: 0;
}
.h3csb-card-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  min-width: 0;
}
.h3csb-clip-num {
  font-size: 12.5px;
  font-weight: 700;
  color: #f0f4fa;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.h3csb-timecode {
  font-size: 11px;
  color: var(--h3b-muted, #aab1bd);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
  overflow: visible;
  text-overflow: clip;
}
.h3csb-badge {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border-radius: 999px;
  font-size: 10.5px;
  font-weight: 600;
  line-height: 1.35;
  white-space: nowrap;
  flex-shrink: 0;
}
.h3csb-badge-ok {
  background: rgba(54, 158, 98, 0.2);
  color: #9be2b8;
  border: 1px solid rgba(54, 158, 98, 0.4);
}
.h3csb-badge-warn {
  background: rgba(196, 146, 52, 0.2);
  color: #f2cf83;
  border: 1px solid rgba(196, 146, 52, 0.4);
}
.h3csb-badge-danger {
  background: rgba(214, 82, 82, 0.22);
  color: #ffb4b4;
  border: 1px solid rgba(214, 82, 82, 0.45);
}
.h3csb-badge-disabled {
  background: rgba(122, 134, 156, 0.22);
  color: #d7dee9;
  border: 1px dashed var(--h3c-border-control, #6b768c);
}
.h3csb-badge-track {
  background: rgba(111, 163, 239, 0.16);
  color: #9bc0f7;
  border: 1px solid rgba(111, 163, 239, 0.4);
  font-variant-numeric: tabular-nums;
}
.h3csb-badge-join {
  background: rgba(74, 118, 196, 0.2);
  color: #bfd7ff;
  border: 1px solid rgba(91, 132, 201, 0.45);
}
.h3csb-badge-locked {
  background: rgba(246, 196, 83, 0.16);
  color: #f6c453;
  border: 1px solid rgba(246, 196, 83, 0.42);
}
.h3csb-card.is-track-locked {
  border-color: rgba(246, 196, 83, 0.35);
}
.h3csb-badge-structured {
  background: rgba(124, 96, 204, 0.24);
  color: #d7c9ff;
  border: 1px solid rgba(154, 128, 224, 0.45);
}
.h3csb-badge-extend {
  background: rgba(196, 146, 52, 0.22);
  color: #ffd089;
  border: 1px solid rgba(240, 185, 95, 0.48);
  font-variant-numeric: tabular-nums;
}
.h3csb-card-top button.h3csb-badge-extend {
  margin: 0;
  padding: 1px 6px;
  font-family: inherit;
  font-size: 10.5px;
  line-height: 1.35;
  min-height: 0;
  cursor: pointer;
}
.h3csb-card-top button.h3csb-badge-extend:hover {
  background: rgba(196, 146, 52, 0.36);
  border-color: #ffb95f;
  color: #ffebd0;
}
.h3csb-card-top button.h3csb-badge-extend:focus-visible {
  outline: 2px solid #8fbcff;
  outline-offset: 1px;
}
.h3csb-extend-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-height: max(26px, var(--h3c-target-min, 24px));
  padding: 2px 8px;
  border-radius: 5px;
  border: 1px solid #3a414d;
  background: #1b2230;
  color: #dfe3ea;
  font-size: 11.5px;
  font-weight: 600;
  cursor: pointer;
  white-space: nowrap;
}
.h3csb-extend-btn svg {
  width: 13px;
  height: 13px;
  flex-shrink: 0;
  pointer-events: none;
}
.h3csb-extend-btn:hover:not(:disabled) {
  background: #253047;
  border-color: #5b84c9;
  color: #f0f4fa;
}
.h3csb-extend-btn:disabled {
  opacity: 0.42;
  cursor: default;
}
.h3csb-extend-btn:focus-visible {
  outline: 2px solid #8fbcff;
  outline-offset: 1px;
}
.h3csb-card-controls {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  flex-wrap: wrap;
}
.h3csb-controls-left {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
  min-width: 0;
}
.h3csb-join-select {
  background: #141821;
  color: #dfe3ea;
  border: 1px solid #3a414d;
  border-radius: 5px;
  padding: 2px 6px;
  font-size: 12px;
  min-height: 26px;
  max-width: 128px;
}
.h3csb-join-select:disabled {
  opacity: 0.5;
  cursor: default;
}
.h3csb-action-group {
  display: inline-flex;
  align-items: center;
  gap: 3px;
}
.h3csb-icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 26px;
  min-height: 26px;
  padding: 3px 6px;
  border-radius: 5px;
  border: 1px solid #343b49;
  background: #222733;
  color: #cfd6e2;
  font-size: 11px;
  font-weight: 500;
  cursor: pointer;
}
.h3csb-icon-btn:hover:not(:disabled) {
  background: #2c3344;
  border-color: #505c72;
  color: #fff;
}
.h3csb-icon-btn:focus-visible {
  outline: 2px solid #8fbcff;
  outline-offset: 1px;
}
.h3csb-icon-btn:disabled {
  opacity: 0.4;
  cursor: default;
}
.h3csb-icon-btn.is-danger:hover:not(:disabled) {
  background: rgba(186, 56, 56, 0.28);
  border-color: rgba(232, 102, 102, 0.65);
  color: #ffd4d4;
}
.h3csb-stage {
  position: relative;
  border-radius: 7px;
  overflow: hidden;
  background: #10131a;
  border: 1px solid #282e3b;
}
.h3csb-frames {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 2px;
  background: #0d1016;
}
.h3csb-thumb {
  position: relative;
  aspect-ratio: 16 / 9;
  background: #141821;
  overflow: hidden;
  display: flex;
  align-items: center;
  justify-content: center;
}
.h3csb-thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}
.h3csb-thumb-label {
  position: absolute;
  left: 4px;
  bottom: 4px;
  padding: 1px 5px;
  border-radius: 4px;
  font-size: 10px;
  font-weight: 600;
  background: rgba(12, 15, 22, 0.78);
  color: #d6dde8;
  pointer-events: none;
}
.h3csb-thumb-fallback {
  padding: 6px;
  font-size: 11px;
  color: #8892a4;
  text-align: center;
  line-height: 1.3;
}
.h3csb-play-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  min-height: 26px;
  padding: 3px 9px;
  border-radius: 5px;
  border: 1px solid #3c4658;
  background: #232a38;
  color: #eef3fb;
  font-size: 11.5px;
  font-weight: 600;
  cursor: pointer;
  white-space: nowrap;
}
.h3csb-play-btn svg {
  width: 13px;
  height: 13px;
  flex-shrink: 0;
}
.h3csb-play-btn:hover {
  background: rgba(45, 86, 156, 0.92);
  border-color: #8fbcff;
  color: #ffffff;
}
.h3csb-play-btn:focus-visible {
  outline: 2px solid #8fbcff;
  outline-offset: 1px;
}
.h3csb-card.is-playing .h3csb-play-btn {
  background: rgba(61, 107, 184, 0.95);
  border-color: #a9caff;
  color: #ffffff;
}
.h3csb-inline-video {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  object-fit: cover;
  background: #000;
  z-index: 2;
}
.h3csb-video-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 6px 8px;
  background: rgba(168, 42, 42, 0.24);
  border-top: 1px solid rgba(232, 102, 102, 0.45);
  color: #ffd0d0;
  font-size: 11px;
  line-height: 1.35;
}
.h3csb-video-error-text {
  min-width: 0;
  flex: 1 1 auto;
}
.h3csb-video-retry {
  flex: 0 0 auto;
  min-height: 24px;
  padding: 2px 8px;
}
.h3csb-cast-row {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  min-height: 20px;
}
.h3csb-cast-pill {
  display: inline-flex;
  align-items: center;
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 11px;
  background: rgba(108, 138, 196, 0.16);
  color: #c8daf8;
  border: 1px solid rgba(108, 138, 196, 0.34);
}
.h3csb-cast-pill.is-place {
  background: rgba(84, 168, 146, 0.16);
  color: #b7eadc;
  border-color: rgba(84, 168, 146, 0.36);
}
.h3csb-prompt-wrap {
  display: flex;
  flex-direction: column;
  gap: 6px;
  flex: 1 1 auto;
}
.h3csb-prompt-input {
  width: 100%;
  box-sizing: border-box;
  min-height: 62px;
  resize: vertical;
  padding: 6px 8px;
  border-radius: 6px;
  border: 1px solid #323947;
  background: #141821;
  color: #e6ebf2;
  font-family: inherit;
  font-size: 12px;
  line-height: 1.45;
}
.h3csb-prompt-input:focus {
  outline: 2px solid #8fbcff;
  outline-offset: 0;
  border-color: #5b84c9;
}
.h3csb-prompt-input:disabled {
  opacity: 0.6;
  cursor: default;
}
.h3csb-structured-box {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 7px 8px;
  border-radius: 6px;
  background: rgba(124, 96, 204, 0.08);
  border: 1px solid rgba(154, 128, 224, 0.32);
}
.h3csb-structured-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  flex-wrap: wrap;
}
.h3csb-structured-summary {
  margin: 0;
  font-size: 12px;
  line-height: 1.4;
  color: #d2d8e4;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.h3csb-structured-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.h3csb-warnings {
  margin: 0;
  padding: 4px 8px;
  border-radius: 5px;
  background: rgba(214, 82, 82, 0.14);
  border: 1px solid rgba(214, 82, 82, 0.3);
  font-size: 11px;
  color: #ffc2c2;
  line-height: 1.35;
}
`;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = String(text);
  return node;
}

export function injectStoryboardStyle() {
  ensureThemeStyle();
  if (typeof document === 'undefined' || !document.head) return;
  if (document.getElementById?.(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

/**
 * Resolves the playable video mediaFile object for a box (prefers stacked render if present).
 */
export function resolveCardVideoFile(editor, box) {
  if (!editor || !box) return { file: null, isStacked: false, headHandleFrames: 0, tailHandleFrames: 0 };
  const status = editor.statusOf?.(box) ?? null;
  const stackedFile = status?.stack?.file ?? null;
  if (stackedFile) {
    return {
      file: stackedFile,
      isStacked: true,
      headHandleFrames: Math.max(0, Math.trunc(Number(status?.stack?.head_handle_frames) || 0)),
      tailHandleFrames: Math.max(0, Math.trunc(Number(status?.stack?.tail_handle_frames) || 0)),
    };
  }
  const videoFile = status?.video?.file ?? null;
  return { file: videoFile, isStacked: false, headHandleFrames: 0, tailHandleFrames: 0 };
}

/**
 * Returns track-lock status for a specific clip (by box object or index).
 */
export function isShotTrackLocked(editor, boxOrIndex) {
  const state = editor?.state;
  const boxes = state?.boxes ?? [];
  const box = typeof boxOrIndex === 'number' ? boxes[boxOrIndex] : boxOrIndex;
  if (!state || !box || !tracks.isBoxOnLockedTrack(state, box)) {
    return { locked: false, trackId: null, message: '' };
  }
  return {
    locked: true,
    trackId: box.track ?? null,
    message: tracks.trackLockedMessage(state, box.track),
  };
}

function notifyShotTrackLocked(editor, lockInfo) {
  if (!lockInfo?.locked) return;
  if (typeof editor?.notifyTrackLocked === 'function') {
    editor.notifyTrackLocked(lockInfo.trackId ?? lockInfo.message);
  } else {
    editor?.host?.showToast?.(lockInfo.message);
  }
}

/**
 * Returns true if the editor (or a specific clip's track) is currently locked against mutations.
 */
export function isEditorMutationLocked(editor, boxOrIndex = null) {
  if (!editor) return true;
  if (Array.isArray(editor.readOnly) && editor.readOnly.length > 0) return true;
  if (editor.promptDraftsReady?.() === false) return true;
  if (boxOrIndex !== null && boxOrIndex !== undefined) {
    if (isShotTrackLocked(editor, boxOrIndex).locked) return true;
  }
  return false;
}

/**
 * Reorders a single shot from `fromIndex` to `toIndex` via TimelineEditor.move,
 * preserving single-selection focus, stack-to-Cut safety, marker reconciliation, and undo steps.
 */
export function reorderShotInEditor(editor, fromIndex, toIndex) {
  if (!editor || isEditorMutationLocked(editor)) return false;
  const boxes = editor.state?.boxes ?? [];
  if (
    !Number.isInteger(fromIndex)
    || !Number.isInteger(toIndex)
    || fromIndex < 0
    || toIndex < 0
    || fromIndex >= boxes.length
    || toIndex >= boxes.length
    || fromIndex === toIndex
  ) {
    return false;
  }
  const box = boxes[fromIndex];
  if (!box) return false;
  const fromLock = isShotTrackLocked(editor, box);
  if (fromLock.locked) {
    notifyShotTrackLocked(editor, fromLock);
    return false;
  }
  const toLock = isShotTrackLocked(editor, boxes[toIndex]);
  if (toLock.locked) {
    notifyShotTrackLocked(editor, toLock);
    return false;
  }
  editor.select(fromIndex);
  editor.selectedIds = new Set([box.id]);
  editor.selectionAnchor = fromIndex;
  const delta = toIndex - fromIndex;
  if (tracks.enabled(editor.state)) {
    const step = delta < 0 ? -1 : 1;
    const steps = Math.abs(delta);
    for (let i = 0; i < steps; i += 1) {
      editor.move(step);
    }
    return true;
  }
  editor.move(delta);
  return true;
}

/**
 * Updates a clip's join mode (`continue`, `cut`, `new_scene`, or `transition`)
 * with undo steps, downstream outdated marking, and TimelineEditor.commit().
 */
export function setShotJoinMode(editor, index, nextKind) {
  if (!editor || isEditorMutationLocked(editor)) return false;
  const boxes = editor.state?.boxes ?? [];
  const box = boxes[index];
  if (!box) return false;
  const lockInfo = isShotTrackLocked(editor, box);
  if (lockInfo.locked) {
    notifyShotTrackLocked(editor, lockInfo);
    return false;
  }
  const kind = model.JOINS.includes(nextKind) ? nextKind : 'continue';
  const prevKind = model.joinKind(box);
  if (kind === prevKind) return false;
  if (kind === 'continue' && index > 0 && videoLayers.continueAfterStack(editor.state, index - 1)) {
    return false;
  }
  const context = editor.host?.context?.() ?? 39;
  const note = box.join?.note ?? '';
  editor.select(index);
  editor.host?.undoStep?.();
  model.setJoin(editor.state, index, kind, note, context);
  model.markDownstreamOutdated(editor.state, box.id);
  editor.commit();
  editor.host?.undoStep?.();
  return true;
}

function reconcileChildren(parent, desired) {
  const desiredSet = new Set(desired);
  for (const child of [...parent.childNodes]) {
    if (!desiredSet.has(child)) {
      parent.removeChild(child);
    }
  }
  let prev = null;
  for (let i = 0; i < desired.length; i += 1) {
    const node = desired[i];
    const currentAtIdx = parent.childNodes[i] ?? null;
    if (currentAtIdx === node) {
      prev = node;
      continue;
    }
    if (prev === null) {
      if (node.parentNode === parent) parent.removeChild(node);
      if (typeof parent.prepend === 'function') parent.prepend(node);
      else parent.append(node);
    } else if (typeof prev.after === 'function') {
      prev.after(node);
    } else {
      parent.append(node);
    }
    prev = node;
  }
}

export class StoryboardView {
  constructor({ studio = null, editor = null, confirmFlatten = null } = {}) {
    this.studio = studio;
    this._directEditor = editor;
    this._confirmFlatten = confirmFlatten;
    this.active = false;
    this.filter = 'all';
    this.colorFilters = new Set();
    this.colorFilterButtons = {};
    this._colorPopoverEl = null;
    this._colorPopoverBoxId = null;
    this._colorPopoverTrigger = null;
    this._colorPopoverCleanup = null;
    this._dragFromIndex = null;
    this._inlineVideoEl = null;
    this._inlineReverseStepper = null;
    this._playingBoxId = null;
    this._playingCardEl = null;
    this._playingPlayBtn = null;
    this._playingByHover = false;
    this._playingVideoKey = null;
    this._hoverTimer = null;
    this._editingPromptBoxId = null;
    this._selectingClip = false;
    this._sceneCache = new Map();
    this._cardCache = new Map();
    this._videoErrorStages = new Set();
    this._cachedEditor = null;
    this._renderSeq = 0;

    injectStoryboardStyle();
    this.root = el('div', 'h3csb-root');
    this.root.dataset.h3cSurface = 'storyboard';

    this.headerEl = el('div', 'h3csb-header');
    const headLeft = el('div', 'h3csb-header-left');
    this.backToViewerBtn = el('button', 'h3csb-back-btn');
    this.backToViewerBtn.type = 'button';
    this.backToViewerBtn.setAttribute('aria-label', 'Back to Viewer');
    this.backToViewerBtn.title = 'Back to Viewer';
    this.backToViewerBtn.append(icon('left'), el('span', '', 'Back to Viewer'));
    this.backToViewerBtn.hidden = !Boolean(this.studio?.mobileMedia?.matches);
    this.backToViewerBtn.addEventListener('click', () => {
      if (typeof this.studio?.backToViewer === 'function') this.studio.backToViewer();
      else this.setActive(false);
    });
    this.titleEl = el('h2', 'h3csb-title', 'Storyboard');
    this.titleEl.tabIndex = -1;
    this.summaryEl = el('span', 'h3csb-summary', '0 clips');
    headLeft.append(this.backToViewerBtn, this.titleEl, this.summaryEl);

    const headRight = el('div', 'h3csb-header-right');
    this.filterGroup = el('div', 'h3csb-filters');
    this.filterGroup.setAttribute('role', 'group');
    this.filterGroup.setAttribute('aria-label', 'Filter storyboard shots');
    this.filterButtons = {};
    for (const [key, label] of FILTER_OPTIONS) {
      const btn = el('button', 'h3csb-filter-btn', label);
      btn.type = 'button';
      btn.dataset.filter = key;
      btn.setAttribute('aria-pressed', String(key === this.filter));
      btn.addEventListener('click', () => {
        if (key === 'all' && this.filter === 'all' && this.colorFilters.size > 0) {
          this.setColorFilter('');
          return;
        }
        this.setFilter(key);
      });
      this.filterButtons[key] = btn;
      this.filterGroup.append(btn);
    }

    this.colorFilterGroup = el('div', 'h3csb-color-filters');
    this.colorFilterGroup.setAttribute('role', 'group');
    this.colorFilterGroup.setAttribute('aria-label', 'Filter by clip color');
    this.colorFilterGroup.hidden = true;

    this.addClipBtn = el('button', 'h3ct-button h3ct-primary h3csb-add-clip-btn', '+ Add Clip');
    this.addClipBtn.type = 'button';
    this.addClipBtn.title = 'Add a new clip to the end of the sequence';
    this.addClipBtn.addEventListener('click', () => this.addClipAtEnd());

    headRight.append(this.filterGroup, this.colorFilterGroup, this.addClipBtn);
    this.headerEl.append(headLeft, headRight);

    this.lockBannerEl = el('div', 'h3csb-lock-banner');
    this.lockBannerEl.setAttribute('role', 'status');
    this.lockBannerEl.hidden = true;

    this.bodyEl = el('div', 'h3csb-body');
    this.bodyEl.setAttribute('aria-label', 'Storyboard shot grid');

    this.root.append(this.headerEl, this.lockBannerEl, this.bodyEl);
  }

  get editor() {
    return this.studio?.host?.editor ?? this._directEditor ?? null;
  }

  get colorFilter() {
    return this.colorFilters.size ? [...this.colorFilters][0] : '';
  }

  set colorFilter(val) {
    this.colorFilters.clear();
    const norm = val ? model.normalizeClipColor(val) : '';
    if (norm) this.colorFilters.add(norm);
  }

  setActive(on, { render = true } = {}) {
    const next = Boolean(on);
    if (!next) {
      this._closeColorPopover();
      this.stopInlineVideo();
      this._editingPromptBoxId = null;
    }
    this.active = next;
    if (next && render) {
      this.render();
    }
  }

  syncMobileHeader() {
    if (!this.backToViewerBtn) return;
    const isMobile = Boolean(
      this.studio?.mobileMedia?.matches
      ?? (typeof matchMedia === 'function' ? matchMedia(MOBILE_QUERY)?.matches : false),
    );
    this.backToViewerBtn.hidden = !isMobile;
  }

  setFilter(filter) {
    const next = FILTER_OPTIONS.some(([k]) => k === filter) ? filter : 'all';
    if (this.filter === next) return;
    this.filter = next;
    for (const [key, btn] of Object.entries(this.filterButtons)) {
      btn.setAttribute('aria-pressed', String(key === next));
    }
    this.render();
  }

  setColorFilter(color) {
    if (!color) {
      if (!this.colorFilters.size) return;
      this.colorFilters.clear();
      for (const btn of Object.values(this.colorFilterButtons)) {
        btn.setAttribute('aria-pressed', 'false');
      }
      this.render();
      return;
    }
    const norm = model.normalizeClipColor(color);
    if (!norm) return;
    if (this.colorFilters.has(norm)) this.colorFilters.delete(norm);
    else this.colorFilters.add(norm);
    for (const [hex, btn] of Object.entries(this.colorFilterButtons)) {
      btn.setAttribute('aria-pressed', String(this.colorFilters.has(hex)));
    }
    this.render();
  }

  clearFilters() {
    const changed = this.filter !== 'all' || this.colorFilters.size > 0;
    this.filter = 'all';
    this.colorFilters.clear();
    for (const [key, btn] of Object.entries(this.filterButtons)) {
      btn.setAttribute('aria-pressed', String(key === 'all'));
    }
    for (const btn of Object.values(this.colorFilterButtons)) {
      btn.setAttribute('aria-pressed', 'false');
    }
    if (changed) this.render();
  }

  resetForProject() {
    this.closeColorPopover({ restoreFocus: false });
    this.stopInlineVideo();
    this._cachedEditor = null;
    this._sceneCache.clear();
    this._cardCache.clear();
    this._videoErrorStages.clear();
    this._editingPromptBoxId = null;
    this.filter = 'all';
    this.colorFilters.clear();
    for (const [key, btn] of Object.entries(this.filterButtons)) {
      btn.setAttribute('aria-pressed', String(key === 'all'));
    }
    this.colorFilterButtons = {};
    this.colorFilterGroup.replaceChildren();
    this.colorFilterGroup.hidden = true;
    if (this.active) this.render();
  }

  closeColorPopover({ restoreFocus = false } = {}) {
    const wasOpen = Boolean(this._colorPopoverEl || this._colorPopoverCleanup || this._colorPopoverBoxId);
    if (this._colorPopoverCleanup) {
      try { this._colorPopoverCleanup(); } catch { /* ignore */ }
      this._colorPopoverCleanup = null;
    }
    const prevTrigger = this._colorPopoverTrigger;
    if (prevTrigger) {
      prevTrigger.setAttribute?.('aria-expanded', 'false');
    }
    if (this._colorPopoverEl) {
      try { this._colorPopoverEl.remove?.(); } catch { /* ignore */ }
      this._colorPopoverEl = null;
    }
    this._colorPopoverBoxId = null;
    this._colorPopoverTrigger = null;
    if (restoreFocus && prevTrigger && prevTrigger.isConnected !== false) {
      prevTrigger.focus?.();
    }
    return wasOpen;
  }

  _closeColorPopover(opts) {
    return this.closeColorPopover(opts);
  }

  _applyClipColor(clipIndex, boxId, color) {
    const editor = this.editor;
    if (!editor || isEditorMutationLocked(editor)) return false;
    const box = editor.state?.boxes?.[clipIndex];
    if (!box) return false;
    const lockInfo = isShotTrackLocked(editor, box);
    if (lockInfo.locked) {
      notifyShotTrackLocked(editor, lockInfo);
      return false;
    }
    this.closeColorPopover();
    const renderSeqBefore = this._renderSeq;
    const changed = typeof editor.setClipsColor === 'function'
      ? editor.setClipsColor([clipIndex], color)
      : false;
    if (changed && this._renderSeq === renderSeqBefore) {
      this.render();
    }
    const liveTrigger = [...(this.bodyEl.querySelectorAll?.('.h3csb-color-trigger') ?? [])]
      .find((btn) => btn.dataset?.colorTrigger === boxId);
    if (liveTrigger) liveTrigger.focus?.();
    else this.titleEl?.focus?.();
    return Boolean(changed);
  }

  _openColorPopover(clip, triggerBtn) {
    const editor = this.editor;
    if (!editor || !clip || !triggerBtn) return;
    const box = editor.state?.boxes?.[clip.index];
    if (!box) return;
    const locked = isEditorMutationLocked(editor);
    const trackLock = isShotTrackLocked(editor, box);
    const cardLocked = locked || trackLock.locked;
    if (cardLocked) return;

    if (this._colorPopoverBoxId === clip.id && this._colorPopoverEl) {
      this._closeColorPopover({ restoreFocus: true });
      return;
    }
    this._closeColorPopover();

    const activeColor = model.clipColor(box);
    const pop = el('div', 'h3csb-color-popover');
    pop.setAttribute('role', 'dialog');
    pop.setAttribute('aria-label', `Clip ${clip.clipNumber} color label`);
    pop.dataset.colorPopover = clip.id;
    pop.addEventListener('click', (event) => {
      event.stopPropagation?.();
    });
    pop.addEventListener('keydown', (event) => {
      if (event?.key === 'Escape') {
        event.preventDefault?.();
        event.stopPropagation?.();
        this._closeColorPopover({ restoreFocus: true });
      }
    });

    const head = el('div', 'h3csb-color-popover-head');
    head.append(el('span', 'h3csb-color-popover-title', 'Color label'));
    const clearBtn = el('button', 'h3csb-color-popover-clear', 'Clear');
    clearBtn.type = 'button';
    clearBtn.dataset.action = 'clear-clip-color';
    clearBtn.setAttribute('aria-label', `Clear Clip ${clip.clipNumber} color label`);
    clearBtn.disabled = cardLocked || !activeColor;
    clearBtn.addEventListener('click', (event) => {
      event.stopPropagation?.();
      if (clearBtn.disabled) return;
      this._applyClipColor(clip.index, clip.id, '');
    });
    head.append(clearBtn);

    const row = el('div', 'h3csb-color-popover-row');
    row.setAttribute('role', 'group');
    row.setAttribute('aria-label', 'Preset clip colors');
    const swatches = [];
    for (const preset of model.CLIP_COLORS) {
      const swatch = el('button', 'h3csb-color-swatch');
      swatch.type = 'button';
      swatch.dataset.clipColor = preset.color;
      swatch.title = preset.name;
      swatch.setAttribute('aria-label', preset.name);
      swatch.setAttribute('aria-pressed', String(Boolean(activeColor) && preset.color.toUpperCase() === activeColor));
      swatch.disabled = cardLocked;
      if (typeof swatch.style?.setProperty === 'function') swatch.style.setProperty('--swatch-color', preset.color);
      else swatch.style['--swatch-color'] = preset.color;
      swatch.addEventListener('click', (event) => {
        event.stopPropagation?.();
        if (swatch.disabled) return;
        this._applyClipColor(clip.index, clip.id, preset.color);
      });
      swatches.push(swatch);
      row.append(swatch);
    }

    pop.append(head, row);
    this.root.append(pop);

    // Position anchored to trigger button inside Storyboard root without clipping by card overflow
    try {
      const rootRect = this.root.getBoundingClientRect?.();
      const trigRect = triggerBtn.getBoundingClientRect?.();
      if (rootRect && trigRect && rootRect.width > 0) {
        const popW = 232;
        const popH = 82;
        let left = (trigRect.left - rootRect.left) - 8;
        let top = (trigRect.bottom - rootRect.top) + 6;
        if (left + popW > rootRect.width - 12) {
          left = Math.max(12, rootRect.width - popW - 12);
        }
        if (left < 12) left = 12;
        if (rootRect.height > 0 && top + popH > rootRect.height - 12) {
          top = Math.max(12, (trigRect.top - rootRect.top) - popH - 6);
        }
        pop.style.left = `${Math.round(left)}px`;
        pop.style.top = `${Math.round(top)}px`;
      }
    } catch { /* ignore positioning errors in minimal DOMs */ }

    this._colorPopoverEl = pop;
    this._colorPopoverBoxId = clip.id;
    this._colorPopoverTrigger = triggerBtn;
    triggerBtn.setAttribute('aria-expanded', 'true');

    const onDocClick = (event) => {
      if (!this._colorPopoverEl) return;
      const target = event?.target;
      if (target && (this._colorPopoverEl === target || this._colorPopoverEl.contains?.(target)
        || triggerBtn === target || triggerBtn.contains?.(target))) {
        return;
      }
      this._closeColorPopover();
    };
    const onDocKeydown = (event) => {
      if (event?.key === 'Escape') {
        event.preventDefault?.();
        event.stopPropagation?.();
        this._closeColorPopover({ restoreFocus: true });
      }
    };
    const onViewportChange = () => {
      this.closeColorPopover({ restoreFocus: false });
    };
    if (typeof document !== 'undefined') {
      document.addEventListener?.('click', onDocClick);
      document.addEventListener?.('keydown', onDocKeydown);
    }
    this.bodyEl?.addEventListener?.('scroll', onViewportChange, { passive: true });
    if (typeof window !== 'undefined') {
      window.addEventListener?.('resize', onViewportChange);
    }
    this._colorPopoverCleanup = () => {
      if (typeof document !== 'undefined') {
        document.removeEventListener?.('click', onDocClick);
        document.removeEventListener?.('keydown', onDocKeydown);
      }
      this.bodyEl?.removeEventListener?.('scroll', onViewportChange);
      if (typeof window !== 'undefined') {
        window.removeEventListener?.('resize', onViewportChange);
      }
    };

    const activeSwatch = swatches.find((s) => s.getAttribute('aria-pressed') === 'true') ?? swatches[0];
    activeSwatch?.focus?.();
  }

  stopInlineVideo() {
    if (this._hoverTimer) {
      clearTimeout(this._hoverTimer);
      this._hoverTimer = null;
    }
    if (this._inlineReverseStepper) {
      try { this._inlineReverseStepper.stop?.(); } catch { /* ignore */ }
      this._inlineReverseStepper = null;
    }
    if (this._inlineVideoEl) {
      const vid = this._inlineVideoEl;
      this._inlineVideoEl = null;
      try { vid.pause?.(); } catch { /* ignore */ }
      try { vid.removeAttribute?.('src'); } catch { /* ignore */ }
      try { vid.load?.(); } catch { /* ignore */ }
      try { vid.remove?.(); } catch { /* ignore */ }
    }
    if (this._playingCardEl) {
      this._playingCardEl.classList.remove('is-playing');
      this._playingCardEl = null;
    }
    if (this._playingPlayBtn) {
      this._updatePlayBtnLabel(this._playingPlayBtn, false);
      this._playingPlayBtn = null;
    }
    this._playingBoxId = null;
    this._playingByHover = false;
    this._playingVideoKey = null;
  }

  _updatePlayBtnLabel(btn, playing) {
    if (!btn) return;
    const clipNum = btn.dataset.clipNumber || '';
    const label = playing ? `Stop Clip ${clipNum} preview` : `Play Clip ${clipNum} preview`;
    btn.setAttribute('aria-label', label);
    btn.setAttribute('aria-pressed', String(playing));
    btn.title = label;
    btn.replaceChildren(icon(playing ? 'stop' : 'play'), el('span', '', playing ? 'Stop' : 'Play'));
  }

  playCardVideo(clip, cardEl, stageEl, playBtn, { viaHover = false } = {}) {
    const editor = this.editor;
    if (!editor || !clip || !stageEl) return false;
    const box = editor.state?.boxes?.[clip.index];
    if (!box) return false;

    if (this._playingBoxId === box.id) {
      if (viaHover) return true;
      this.stopInlineVideo();
      return false;
    }

    this.stopInlineVideo();
    this._clearVideoError(stageEl);
    const {
      file: videoFile,
      isStacked,
      headHandleFrames = 0,
      tailHandleFrames = 0,
    } = resolveCardVideoFile(editor, box);
    if (!videoFile || typeof editor.host?.viewUrl !== 'function') return false;

    const renderedTotal = model.renderedFrames(editor.state, clip.index);
    const trimIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
    const trimOut = Number.isInteger(box.trim_out) && box.trim_out < renderedTotal ? box.trim_out : renderedTotal;
    const clipSpd = isStacked ? 1 : model.clipSpeed(box);
    const isReversed = isStacked ? false : model.clipReverse(box);
    const pitchPreserve = (isStacked || box.freeze) ? true : model.clipAudioPitchPreserve(box);
    const visibleCount = Math.max(1, model.visibleFrames(editor.state, clip.index));
    const trimInSec = isStacked ? headHandleFrames / model.FPS : trimIn / model.FPS;
    const trimOutSec = isStacked ? (headHandleFrames + visibleCount) / model.FPS : trimOut / model.FPS;
    const isTrimmed = isStacked
      ? (headHandleFrames > 0 || tailHandleFrames > 0)
      : (trimIn > 0 || trimOut < renderedTotal);

    const vid = el('video', 'h3csb-inline-video');
    vid.src = editor.host.viewUrl(videoFile);
    vid.autoplay = !isReversed;
    vid.loop = !isTrimmed && !isReversed;
    vid.playsInline = true;
    vid.preload = 'auto';
    vid.muted = viaHover;
    vid._h3cClipSpeed = clipSpd;
    if (isStacked) vid.dataset.stacked = '1';
    const rate = clampPlaybackRate(clipSpd);
    try {
      vid.defaultPlaybackRate = rate;
      vid.playbackRate = rate;
    } catch { /* ignore */ }
    applyVideoPitchPreserve(vid, pitchPreserve);

    vid.addEventListener('error', () => {
      if (this._inlineVideoEl !== vid) return;
      this.stopInlineVideo();
      this._showVideoError(clip, cardEl, stageEl, playBtn);
    });

    this._inlineVideoEl = vid;
    this._playingBoxId = box.id;
    this._playingCardEl = cardEl;
    this._playingPlayBtn = playBtn;
    this._playingByHover = viaHover;
    this._playingVideoKey = this._cardCache.get(box.id)?.videoKey ?? null;
    cardEl?.classList?.add('is-playing');
    this._updatePlayBtnLabel(playBtn, true);

    if (isReversed) {
      const startReverse = () => {
        if (this._inlineVideoEl !== vid) return;
        this._inlineReverseStepper?.start?.(trimOutSec);
      };
      this._inlineReverseStepper = createReverseVideoStepper(vid, {
        startSec: trimInSec,
        endSec: trimOutSec,
        getRate: () => clampPlaybackRate(clipSpd),
        fps: model.FPS,
        loop: true,
        isActive: () => this._inlineVideoEl === vid && vid.isConnected !== false,
      });
      stageEl.append(vid);
      if ((vid.readyState ?? 0) >= 1 || vid.readyState === undefined) startReverse();
      else vid.addEventListener('loadedmetadata', startReverse, { once: true });
    } else {
      if (trimInSec > 0) {
        const seekStart = () => {
          try { vid.currentTime = trimInSec; } catch { /* ignore */ }
        };
        if ((vid.readyState ?? 0) >= 1) seekStart();
        else vid.addEventListener('loadedmetadata', seekStart, { once: true });
      }
      vid.addEventListener('timeupdate', () => {
        if (this._inlineVideoEl !== vid) return;
        const cur = Number(vid.currentTime) || 0;
        if (isTrimmed && cur >= trimOutSec - 0.01) {
          try { vid.currentTime = trimInSec; } catch { /* ignore */ }
          vid.play?.()?.catch?.(() => {});
        }
      });
      if (isTrimmed) {
        vid.addEventListener('ended', () => {
          if (this._inlineVideoEl !== vid) return;
          try { vid.currentTime = trimInSec; } catch { /* ignore */ }
          vid.play?.()?.catch?.(() => {});
        });
      }
      stageEl.append(vid);
      vid.play?.()?.catch?.(() => {});
    }

    return this._inlineVideoEl === vid;
  }

  _clearVideoError(stageEl) {
    if (!stageEl) return;
    for (const node of stageEl.querySelectorAll?.('.h3csb-video-error') ?? []) {
      node.remove?.();
    }
    this._videoErrorStages.delete(stageEl);
  }

  _showVideoError(clip, cardEl, stageEl, playBtn) {
    if (!stageEl) return;
    this._clearVideoError(stageEl);
    const banner = el('div', 'h3csb-video-error');
    banner.setAttribute('role', 'alert');
    const msg = el('span', 'h3csb-video-error-text', `Clip ${clip.clipNumber} preview failed to load.`);
    const retryBtn = el('button', 'h3csb-icon-btn h3csb-video-retry', 'Retry');
    retryBtn.type = 'button';
    retryBtn.setAttribute('aria-label', `Retry Clip ${clip.clipNumber} preview`);
    retryBtn.addEventListener('click', (event) => {
      event.preventDefault?.();
      event.stopPropagation?.();
      banner.remove?.();
      this._videoErrorStages.delete(stageEl);
      this.playCardVideo(clip, cardEl, stageEl, playBtn, { viaHover: false });
    });
    banner.append(msg, retryBtn);
    stageEl.append(banner);
    this._videoErrorStages.add(stageEl);
  }

  selectClip(index, { revealInspector = false } = {}) {
    const editor = this.editor;
    if (!editor) return;
    const boxes = editor.state?.boxes ?? [];
    if (index < 0 || index >= boxes.length) return;
    const box = boxes[index];
    this._selectingClip = true;
    try {
      if (editor.selected !== index || editor.selectedIds?.size !== 1 || !editor.selectedIds.has(box.id)) {
        editor.select(index);
      }
      const startFrame = tracks.startFrame(editor.state, box.id, (_, i) => model.visibleFrames(editor.state, i));
      editor.setPlayhead?.(startFrame);
      if (this.studio) {
        this.studio.inspect({ kind: 'clip', box: box.id, reveal: revealInspector });
      }
    } finally {
      this._selectingClip = false;
    }
    this._syncSelectionHighlight();
  }

  _syncSelectionHighlight() {
    const editor = this.editor;
    const selectedId = editor?.box?.()?.id ?? null;
    for (const card of this.bodyEl.querySelectorAll?.('.h3csb-card') ?? []) {
      const boxId = card.dataset?.boxId ?? null;
      const isSel = Boolean(selectedId && boxId === selectedId);
      card.classList.toggle('is-selected', isSel);
      if (isSel) card.setAttribute('aria-current', 'true');
      else card.removeAttribute?.('aria-current');
      const cached = boxId ? this._cardCache.get(boxId) : null;
      if (cached && cached.card === card) {
        cached.isSelected = isSel;
      }
    }
  }

  addClipAtEnd() {
    const editor = this.editor;
    if (!editor || isEditorMutationLocked(editor)) return false;
    editor.addBox();
    this.render();
    return true;
  }

  addClipAfter(index) {
    const editor = this.editor;
    if (!editor || isEditorMutationLocked(editor)) return false;
    const boxes = editor.state?.boxes ?? [];
    if (index < 0 || index >= boxes.length) return false;
    const targetBox = boxes[index];
    const lockInfo = isShotTrackLocked(editor, targetBox);
    if (lockInfo.locked) {
      notifyShotTrackLocked(editor, lockInfo);
      return false;
    }
    if (tracks.enabled(editor.state)) {
      const start = tracks.startFrame(editor.state, targetBox.id, (_, i) => model.visibleFrames(editor.state, i));
      const end = start + model.visibleFrames(editor.state, index);
      if (editor.trackEditor && targetBox.track) {
        editor.trackEditor.selectedTrack = targetBox.track;
      }
      editor.setPlayhead?.(end);
      editor.addBox();
      this.render();
      return true;
    }
    const beforeCount = boxes.length;
    editor.addBox();
    const newIndex = editor.state.boxes.length - 1;
    const desiredIndex = index + 1;
    if (editor.state.boxes.length > beforeCount && desiredIndex < newIndex) {
      editor.move(desiredIndex - newIndex);
    }
    this.render();
    return true;
  }

  duplicateClip(index) {
    const editor = this.editor;
    if (!editor || isEditorMutationLocked(editor)) return false;
    const boxes = editor.state?.boxes ?? [];
    if (index < 0 || index >= boxes.length) return false;
    const lockInfo = isShotTrackLocked(editor, boxes[index]);
    if (lockInfo.locked) {
      notifyShotTrackLocked(editor, lockInfo);
      return false;
    }
    editor.select(index);
    editor.selectedIds = new Set([boxes[index].id]);
    editor.selectionAnchor = index;
    editor.duplicate();
    this.render();
    return true;
  }

  deleteClip(index) {
    const editor = this.editor;
    if (!editor || isEditorMutationLocked(editor)) return false;
    const boxes = editor.state?.boxes ?? [];
    if (index < 0 || index >= boxes.length) return false;
    const lockInfo = isShotTrackLocked(editor, boxes[index]);
    if (lockInfo.locked) {
      notifyShotTrackLocked(editor, lockInfo);
      return false;
    }
    const boxId = boxes[index].id;
    if (this._playingBoxId === boxId) this.stopInlineVideo();
    editor.select(index);
    editor.selectedIds = new Set([boxId]);
    editor.selectionAnchor = index;
    const ok = editor.deleteSelected({ lift: false });
    if (ok && typeof ok.then === 'function') {
      return ok.then((deleted) => {
        this.render();
        return Boolean(deleted);
      });
    }
    this.render();
    return ok;
  }

  async requestFlattenPromptSpec(index, opener = null) {
    const editor = this.editor;
    if (!editor || isEditorMutationLocked(editor)) return false;
    const box = editor.state?.boxes?.[index];
    if (!box?.prompt_spec) return false;
    const lockInfo = isShotTrackLocked(editor, box);
    if (lockInfo.locked) {
      notifyShotTrackLocked(editor, lockInfo);
      return false;
    }
    editor.select(index);
    let confirmed = false;
    if (typeof this._confirmFlatten === 'function') {
      confirmed = Boolean(await this._confirmFlatten({ clipNumber: index + 1, box }));
    } else {
      confirmed = await openConfirmDialog({
        title: `Flatten Clip ${index + 1} to raw text?`,
        message: `Clip ${index + 1} uses ${PROMPT_MODE_LABELS.structured}. Flattening compiles its structured sections into raw prompt text and removes structured fields.`,
        confirmLabel: 'Flatten to Raw Text',
        cancelLabel: 'Keep Structured',
        danger: false,
        fallbackFocus: opener,
      });
    }
    if (!confirmed) return false;
    if (isEditorMutationLocked(editor, index)) {
      notifyShotTrackLocked(editor, isShotTrackLocked(editor, index));
      return false;
    }
    editor.select(index);
    const ok = editor.detachPromptSpec({ skipConfirm: true });
    if (ok) this.render();
    return ok;
  }

  _syncColorFilterChips(boxes) {
    const usedSet = new Set();
    for (const box of boxes ?? []) {
      const hex = model.clipColor(box);
      if (hex) usedSet.add(hex);
    }
    const orderedColors = [];
    for (const preset of model.CLIP_COLORS) {
      const hex = preset.color.toUpperCase();
      if (usedSet.has(hex)) {
        orderedColors.push(hex);
        usedSet.delete(hex);
      }
    }
    for (const customHex of usedSet) orderedColors.push(customHex);

    for (const activeHex of [...this.colorFilters]) {
      if (!orderedColors.includes(activeHex)) {
        this.colorFilters.delete(activeHex);
      }
    }
    this.colorFilterButtons = {};
    this.colorFilterGroup.replaceChildren();
    if (!orderedColors.length) {
      this.colorFilterGroup.hidden = true;
      return;
    }
    this.colorFilterGroup.hidden = false;
    for (const hex of orderedColors) {
      const name = model.clipColorName(hex);
      const chip = el('button', 'h3csb-color-chip');
      chip.type = 'button';
      chip.dataset.clipColor = hex;
      chip.setAttribute('aria-pressed', String(this.colorFilters.has(hex)));
      chip.setAttribute('aria-label', `Filter by ${name} clips`);
      chip.title = `Filter by ${name} clips`;
      if (typeof chip.style?.setProperty === 'function') chip.style.setProperty('--h3c-clip-color', hex);
      else chip.style['--h3c-clip-color'] = hex;
      const dot = el('span', 'h3csb-color-dot');
      dot.setAttribute('aria-hidden', 'true');
      chip.append(dot, el('span', '', name));
      chip.addEventListener('click', () => this.setColorFilter(hex));
      this.colorFilterButtons[hex] = chip;
      this.colorFilterGroup.append(chip);
    }
    if (this.colorFilters.size > 0) {
      const clearColorBtn = el('button', 'h3csb-color-clear', 'Clear');
      clearColorBtn.type = 'button';
      clearColorBtn.dataset.action = 'clear-color-filters';
      clearColorBtn.setAttribute('aria-label', 'Clear color filters');
      clearColorBtn.title = 'Clear active color filters';
      clearColorBtn.addEventListener('click', () => this.setColorFilter(''));
      this.colorFilterGroup.append(clearColorBtn);
    }
  }

  _sequenceShowsTrackBadges(state) {
    const boxes = state?.boxes ?? [];
    if (boxes.some((b) => Array.isArray(b?.layers) && b.layers.length > 0)) return true;
    if (!tracks.enabled(state)) return false;
    const videoTracks = (state.tracks ?? []).filter((t) => t?.type === 'video');
    if (videoTracks.length > 1) return true;
    return boxes.some((b) => b?.track && String(b.track).toLowerCase() !== 'v1');
  }

  _clipTrackLabel(state, box, showTrackBadge) {
    if (!showTrackBadge || !box) return '';
    const base = box.track ? String(box.track).toUpperCase() : 'V1';
    const layerCount = Array.isArray(box.layers) ? box.layers.length : 0;
    return layerCount > 0 ? `${base}+${layerCount}` : base;
  }

  _computeCardState(clip, totalClips, locked, { showTrackBadge = false, trackIndex = null, ctxFrames = 39 } = {}) {
    const editor = this.editor;
    const box = editor.state.boxes[clip.index];
    const trackLock = isShotTrackLocked(editor, box);
    const cardLocked = locked || trackLock.locked;
    const isDisabled = model.clipDisabled(box);
    const clipColor = clip.color || model.clipColor(box);
    const colorName = clip.colorName || (clipColor ? model.clipColorName(clipColor) : '');
    const trackLabel = this._clipTrackLabel(editor.state, box, showTrackBadge);
    const trackLocked = tracks.isBoxOnLockedTrack(editor.state, box);
    const trackLockedMessage = trackLocked ? tracks.trackLockedMessage(editor.state, box.track) : '';
    const pendingExtend = formatPendingExtendBadge(box, clip.renderStatus);
    const videoInfo = resolveCardVideoFile(editor, box);
    const hasViewUrl = typeof editor.host?.viewUrl === 'function';
    const currentJoin = model.joinKind(box);
    const stackBlocksContinue = clip.index > 0 && videoLayers.continueAfterStack(editor.state, clip.index - 1);
    const isRendered = Boolean(editor.isClipRendered ? editor.isClipRendered(clip.index) : clip.isRendered);
    const headElig = canGenerativeExtend(editor.state, clip.index, 'head', { contextFrames: ctxFrames, trackIndex });
    const tailElig = canGenerativeExtend(editor.state, clip.index, 'tail', { contextFrames: ctxFrames, trackIndex });
    const isFirstClip = clip.index === 0;
    const isLastClip = clip.index >= totalClips - 1;

    const videoFileKey = typeof videoInfo.file === 'string'
      ? videoInfo.file
      : (videoInfo.file
        ? `${videoInfo.file.type ?? ''}:${videoInfo.file.subfolder ?? ''}:${videoInfo.file.filename ?? ''}:${videoInfo.file.v ?? ''}:${videoInfo.file.download_url ?? ''}`
        : '');
    const resolvedVideoUrl = (hasViewUrl && videoInfo.file)
      ? String(editor.host.viewUrl(videoInfo.file) ?? '')
      : '';
    const videoKey = JSON.stringify([
      videoFileKey,
      resolvedVideoUrl,
      hasViewUrl,
      Boolean(videoInfo.isStacked),
      videoInfo.headHandleFrames ?? 0,
      videoInfo.tailHandleFrames ?? 0,
      clip.renderedFrames ?? null,
      clip.visibleFrames ?? null,
      box.trim_in ?? null,
      box.trim_out ?? null,
      model.clipSpeed(box),
      model.clipReverse(box),
      model.clipAudioPitchPreserve(box),
      Boolean(box.freeze),
    ]);

    const baseFingerprint = JSON.stringify([
      clip.id,
      clip.index,
      clip.clipNumber,
      isFirstClip,
      isLastClip,
      locked,
      trackLock.locked,
      trackLock.message,
      trackLocked,
      trackLockedMessage,
      isDisabled,
      clipColor,
      colorName,
      trackLabel,
      clip.isFlagged,
      clip.renderStatus,
      clip.isRendered,
      isRendered,
      clip.join.label,
      pendingExtend ? [pendingExtend.label, pendingExtend.direction, pendingExtend.addedFrames ?? 0] : null,
      clip.startTimecode,
      clip.durationSeconds,
      clip.incomingThumb?.url ?? '',
      clip.incomingThumb?.kind ?? '',
      clip.incomingThumb?.fallbackText ?? '',
      clip.outgoingThumb?.url ?? '',
      clip.outgoingThumb?.kind ?? '',
      clip.outgoingThumb?.fallbackText ?? '',
      videoKey,
      currentJoin,
      stackBlocksContinue,
      headElig.allowed,
      headElig.canRevealHandle,
      headElig.canGenerate,
      headElig.handleFrames,
      headElig.maxGenerativeFrames,
      headElig.reason,
      tailElig.allowed,
      tailElig.canRevealHandle,
      tailElig.canGenerate,
      tailElig.handleFrames,
      tailElig.maxGenerativeFrames,
      tailElig.reason,
      clip.castPills.map((p) => `${p.id}|${p.name}|${p.kind}|${p.lookLabel}`),
      Boolean(box.prompt_spec),
      box.prompt_spec ? clip.promptSummary : String(box.prompt ?? ''),
      clip.telemetry.allWarnings.length,
      clip.telemetry.allWarnings[0] ?? '',
    ]);

    return {
      box,
      trackLock,
      cardLocked,
      isDisabled,
      clipColor,
      colorName,
      trackLabel,
      trackLocked,
      trackLockedMessage,
      pendingExtend,
      videoInfo,
      hasViewUrl,
      currentJoin,
      stackBlocksContinue,
      isRendered,
      headElig,
      tailElig,
      videoKey,
      baseFingerprint,
      isSelected: Boolean(clip.isSelected),
    };
  }

  render() {
    this._renderSeq += 1;
    this.syncMobileHeader();
    const editor = this.editor;
    if (!editor) {
      this._cachedEditor = null;
      this.stopInlineVideo();
      this._sceneCache.clear();
      this._cardCache.clear();
      this._videoErrorStages.clear();
      this.summaryEl.textContent = '0 clips';
      this.addClipBtn.disabled = true;
      this.lockBannerEl.hidden = true;
      this._syncColorFilterChips([]);
      this.bodyEl.replaceChildren();
      return;
    }

    if (editor !== this._cachedEditor) {
      this.stopInlineVideo();
      this._sceneCache.clear();
      this._cardCache.clear();
      this._videoErrorStages.clear();
      this._editingPromptBoxId = null;
      this._cachedEditor = editor;
    }

    if (this._selectingClip) {
      this._syncSelectionHighlight();
      return;
    }

    // Preserve active inline prompt textarea while user is actively typing in it.
    const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
    if (
      this._editingPromptBoxId
      && activeEl
      && activeEl.classList?.contains?.('h3csb-prompt-input')
      && activeEl.dataset?.boxId === this._editingPromptBoxId
      && this.bodyEl.contains?.(activeEl)
    ) {
      this._syncSelectionHighlight();
      return;
    }

    this._closeColorPopover();

    // Clear stale inline video error banners on re-render.
    if (this._videoErrorStages.size > 0) {
      for (const stageEl of [...this._videoErrorStages]) {
        this._clearVideoError(stageEl);
      }
    }
    const locked = isEditorMutationLocked(editor);
    this.addClipBtn.disabled = locked;
    if (editor.readOnly?.length) {
      this.lockBannerEl.textContent = 'Timeline is read-only. Reordering, prompt edits, and card actions are disabled.';
      this.lockBannerEl.hidden = false;
    } else if (editor.promptDraftsReady?.() === false) {
      this.lockBannerEl.textContent = 'Unapplied prompt drafts or active render lock. Apply or cancel drafts before editing Storyboard cards.';
      this.lockBannerEl.hidden = false;
    } else {
      this.lockBannerEl.textContent = '';
      this.lockBannerEl.hidden = true;
    }

    const boxes = editor.state?.boxes ?? [];
    this._syncColorFilterChips(boxes);
    const showTrackBadge = this._sequenceShowsTrackBadges(editor.state);

    const sheet = buildContinuitySheetModel(editor);
    const trackIndex = sheet.trackIndex ?? null;
    const totalClips = sheet.totalClips;
    const totalScenes = sheet.totalScenes;
    const flaggedCount = sheet.flaggedCount;
    this.summaryEl.textContent = `${totalClips} ${totalClips === 1 ? 'clip' : 'clips'} · ${totalScenes} ${totalScenes === 1 ? 'scene' : 'scenes'} · ${sheet.totalTimecode}${flaggedCount ? ` · ${flaggedCount} flagged` : ''}`;

    const filteredScenes = [];
    for (const scene of sheet.scenes) {
      const matching = scene.clips.filter((clip) => {
        const box = boxes[clip.index];
        if (this.filter === 'flagged' && !clip.isFlagged) return false;
        if (this.filter === 'unrendered' && clip.isRendered) return false;
        if (this.filter === 'disabled' && !model.clipDisabled(box)) return false;
        if (this.colorFilters.size > 0 && !this.colorFilters.has(clip.color || model.clipColor(box))) return false;
        return true;
      });
      if (matching.length) {
        filteredScenes.push({ ...scene, clips: matching });
      }
    }

    if (!totalClips) {
      if (this._playingBoxId || this._inlineVideoEl) this.stopInlineVideo();
      this._sceneCache.clear();
      this._cardCache.clear();
      this.bodyEl.replaceChildren();
      const empty = el('div', 'h3csb-empty');
      empty.append(
        el('h3', 'h3csb-empty-title', 'No shots in this sequence yet'),
        el('p', 'h3csb-empty-text', 'Add your first clip to start planning shots visually on the Storyboard.'),
      );
      const startBtn = el('button', 'h3ct-button h3ct-primary', '+ Add Clip 1');
      startBtn.type = 'button';
      startBtn.disabled = locked;
      startBtn.addEventListener('click', () => this.addClipAtEnd());
      empty.append(startBtn);
      this.bodyEl.append(empty);
      return;
    }

    if (!filteredScenes.length) {
      if (this._playingBoxId || this._inlineVideoEl) this.stopInlineVideo();
      this._sceneCache.clear();
      this._cardCache.clear();
      this.bodyEl.replaceChildren();
      const empty = el('div', 'h3csb-empty');
      empty.append(
        el('h3', 'h3csb-empty-title', 'No shots match this filter'),
        el('p', 'h3csb-empty-text', 'Switch back to All to see every shot in the sequence.'),
      );
      const resetBtn = el('button', 'h3ct-button', 'Show all shots');
      resetBtn.type = 'button';
      resetBtn.addEventListener('click', () => this.clearFilters());
      empty.append(resetBtn);
      this.bodyEl.append(empty);
      return;
    }

    const ctxFrames = editor.host?.context?.() ?? 39;
    const nextSceneNumbers = new Set();
    const nextCardKeys = new Set();
    const seenBoxIds = new Set();
    const desiredSections = [];
    let playingClipStillValid = false;

    for (const scene of filteredScenes) {
      nextSceneNumbers.add(scene.sceneNumber);
      let sceneEntry = this._sceneCache.get(scene.sceneNumber);
      const metaText = `${scene.clips.length} ${scene.clips.length === 1 ? 'shot' : 'shots'} · ${scene.startTimecode} – ${scene.endTimecode}`;
      if (!sceneEntry) {
        const section = el('section', 'h3csb-scene');
        section.dataset.sceneNumber = String(scene.sceneNumber);
        const head = el('div', 'h3csb-scene-head');
        const titleEl = el('h3', 'h3csb-scene-title', scene.title);
        const metaEl = el('span', 'h3csb-scene-meta', metaText);
        head.append(titleEl, metaEl);
        const grid = el('div', 'h3csb-grid');
        section.append(head, grid);
        sceneEntry = { section, titleEl, metaEl, grid, title: scene.title, metaText };
        this._sceneCache.set(scene.sceneNumber, sceneEntry);
      } else {
        if (sceneEntry.title !== scene.title) {
          sceneEntry.titleEl.textContent = scene.title;
          sceneEntry.title = scene.title;
        }
        if (sceneEntry.metaText !== metaText) {
          sceneEntry.metaEl.textContent = metaText;
          sceneEntry.metaText = metaText;
        }
      }

      const desiredCards = [];
      for (const clip of scene.clips) {
        const rawId = typeof clip.id === 'string' && clip.id.length > 0 ? clip.id : '';
        const cardKey = rawId && !seenBoxIds.has(rawId) ? rawId : `__fallback_${clip.index}`;
        if (rawId) seenBoxIds.add(rawId);
        nextCardKeys.add(cardKey);
        const cardState = this._computeCardState(clip, totalClips, locked, {
          showTrackBadge,
          trackIndex,
          ctxFrames,
        });
        const isPlayingThis = Boolean(this._playingBoxId && this._playingBoxId === cardKey);
        if (isPlayingThis) {
          const canKeepPlaying = Boolean(
            clip.isRendered
            && cardState.videoInfo.file
            && cardState.hasViewUrl
            && (!this._playingVideoKey || this._playingVideoKey === cardState.videoKey),
          );
          if (canKeepPlaying) {
            playingClipStillValid = true;
          } else {
            this.stopInlineVideo();
          }
        }

        const prev = this._cardCache.get(cardKey);
        if (prev && prev.baseFingerprint === cardState.baseFingerprint) {
          if (prev.isSelected !== cardState.isSelected) {
            prev.card.classList.toggle('is-selected', cardState.isSelected);
            if (cardState.isSelected) prev.card.setAttribute('aria-current', 'true');
            else prev.card.removeAttribute?.('aria-current');
            prev.isSelected = cardState.isSelected;
          }
          prev.videoKey = cardState.videoKey;
          desiredCards.push(prev.card);
        } else {
          if (isPlayingThis) {
            this.stopInlineVideo();
            playingClipStillValid = false;
          }
          const card = this._renderCard(clip, totalClips, locked, {
            showTrackBadge,
            trackIndex,
            cardState,
          });
          this._cardCache.set(cardKey, {
            card,
            baseFingerprint: cardState.baseFingerprint,
            isSelected: cardState.isSelected,
            videoKey: cardState.videoKey,
          });
          desiredCards.push(card);
        }
      }

      reconcileChildren(sceneEntry.grid, desiredCards);
      desiredSections.push(sceneEntry.section);
    }

    if ((this._playingBoxId || this._inlineVideoEl) && !playingClipStillValid) {
      this.stopInlineVideo();
    }

    for (const sceneNum of [...this._sceneCache.keys()]) {
      if (!nextSceneNumbers.has(sceneNum)) this._sceneCache.delete(sceneNum);
    }
    for (const cardKey of [...this._cardCache.keys()]) {
      if (!nextCardKeys.has(cardKey)) this._cardCache.delete(cardKey);
    }

    reconcileChildren(this.bodyEl, desiredSections);
  }

  _renderCard(clip, totalClips, locked, { showTrackBadge = false, trackIndex = null, cardState = null } = {}) {
    const editor = this.editor;
    const ctxFrames = editor.host?.context?.() ?? 39;
    const computed = cardState ?? this._computeCardState(clip, totalClips, locked, {
      showTrackBadge,
      trackIndex,
      ctxFrames,
    });
    const {
      box,
      trackLock,
      cardLocked,
      isDisabled,
      clipColor,
      colorName,
      trackLabel,
      trackLocked,
      trackLockedMessage,
      pendingExtend,
      videoInfo,
      hasViewUrl,
      currentJoin,
      stackBlocksContinue,
      isRendered,
      headElig,
      tailElig,
    } = computed;

    const card = el(
      'article',
      `h3csb-card${clip.isSelected ? ' is-selected' : ''}${clip.isFlagged ? ' is-flagged' : ''}${isDisabled ? ' is-disabled' : ''}${trackLock.locked ? ' is-track-locked' : ''}`,
    );
    card.dataset.boxId = clip.id;
    card.dataset.clipIndex = String(clip.index);
    card.dataset.clipNumber = String(clip.clipNumber);
    if (trackLock.locked) card.dataset.trackLocked = '1';
    card.dataset.disabled = isDisabled ? '1' : '0';
    if (clipColor) {
      card.dataset.clipColor = clipColor;
      card.dataset.clipColorName = colorName;
      if (typeof card.style?.setProperty === 'function') card.style.setProperty('--h3c-clip-color', clipColor);
      else card.style['--h3c-clip-color'] = clipColor;
    }
    if (trackLabel) {
      card.dataset.track = trackLabel;
    }
    const labelParts = [`Clip ${clip.clipNumber}`];
    if (trackLabel) labelParts.push(trackLabel);
    if (colorName) labelParts.push(colorName);
    card.setAttribute('aria-label', `${labelParts.join(', ')}${isDisabled ? ' (disabled)' : ''}`);
    if (clip.isSelected) card.setAttribute('aria-current', 'true');
    card.draggable = !cardLocked;

    // Selection on card click (without stealing clicks from buttons/selects/textareas)
    card.addEventListener('click', (event) => {
      const tag = String(event.target?.tagName ?? '').toUpperCase();
      if (tag === 'BUTTON' || tag === 'SELECT' || tag === 'OPTION' || tag === 'TEXTAREA' || tag === 'INPUT'
        || event.target?.closest?.('button, select, textarea, input')) {
        return;
      }
      this.selectClip(clip.index, { revealInspector: false });
    });

    // Drag-and-drop reordering
    card.addEventListener('dragstart', (event) => {
      if (cardLocked) {
        event.preventDefault?.();
        return;
      }
      this._dragFromIndex = clip.index;
      card.classList.add('is-dragging');
      try {
        event.dataTransfer?.setData?.('text/plain', String(clip.index));
        if (event.dataTransfer) event.dataTransfer.effectAllowed = 'move';
      } catch { /* ignore */ }
    });
    card.addEventListener('dragover', (event) => {
      if (cardLocked || this._dragFromIndex == null || this._dragFromIndex === clip.index) return;
      event.preventDefault?.();
      card.classList.add('is-drop-target');
    });
    card.addEventListener('dragleave', () => {
      card.classList.remove('is-drop-target');
    });
    card.addEventListener('drop', (event) => {
      event.preventDefault?.();
      card.classList.remove('is-drop-target');
      let fromIdx = this._dragFromIndex;
      if (fromIdx == null) {
        const raw = event.dataTransfer?.getData?.('text/plain');
        if (raw !== '' && raw != null && Number.isFinite(Number(raw))) {
          fromIdx = Number(raw);
        }
      }
      this._dragFromIndex = null;
      if (fromIdx != null && fromIdx !== clip.index) {
        if (reorderShotInEditor(editor, fromIdx, clip.index)) {
          this.render();
        }
      }
    });
    card.addEventListener('dragend', () => {
      this._dragFromIndex = null;
      card.classList.remove('is-dragging');
      for (const node of this.bodyEl.querySelectorAll?.('.is-drop-target') ?? []) {
        node.classList.remove('is-drop-target');
      }
    });

    // Two-row card header:
    // Row 1: Clip number, optional track badge, join badge, and status badges (Disabled + health)
    // Row 2: Full unclipped start timecode and duration
    const cardHeader = el('div', 'h3csb-card-header');
    const top = el('div', 'h3csb-card-top');
    const idGroup = el('div', 'h3csb-card-id');
    idGroup.append(el('span', 'h3csb-clip-num', `Clip ${clip.clipNumber}`));
    const colorBtn = el('button', `h3csb-color-trigger${clipColor ? ' has-color' : ''}`);
    colorBtn.type = 'button';
    colorBtn.dataset.colorTrigger = clip.id;
    colorBtn.dataset.clipIndex = String(clip.index);
    if (clipColor) {
      colorBtn.dataset.clipColor = clipColor;
      colorBtn.dataset.clipColorName = colorName;
      if (typeof colorBtn.style?.setProperty === 'function') colorBtn.style.setProperty('--h3c-clip-color', clipColor);
      else colorBtn.style['--h3c-clip-color'] = clipColor;
    }
    colorBtn.setAttribute('aria-haspopup', 'dialog');
    colorBtn.setAttribute('aria-expanded', 'false');
    colorBtn.setAttribute(
      'aria-label',
      colorName ? `Clip ${clip.clipNumber} color label: ${colorName}` : `Set Clip ${clip.clipNumber} color label`,
    );
    colorBtn.title = trackLock.locked
      ? trackLock.message
      : locked
        ? (colorName ? `Color label: ${colorName} (read-only)` : 'Color label (read-only)')
        : (colorName ? `Color label: ${colorName}` : 'Set color label');
    colorBtn.disabled = cardLocked;
    colorBtn.addEventListener('click', (event) => {
      event.preventDefault?.();
      event.stopPropagation?.();
      if (colorBtn.disabled) return;
      this._openColorPopover(clip, colorBtn);
    });
    idGroup.append(colorBtn);
    if (trackLabel) {
      idGroup.append(el('span', 'h3csb-badge h3csb-badge-track', trackLabel));
    }
    idGroup.append(el('span', 'h3csb-badge h3csb-badge-join', clip.join.label));
    if (trackLock.locked) {
      const lockBadge = el('span', 'h3csb-badge h3csb-badge-locked', 'Locked');
      lockBadge.dataset.trackLockBadge = '1';
      lockBadge.title = trackLock.message;
      idGroup.append(lockBadge);
    }

    const badgeGroup = el('div', 'h3csb-card-badges');
    if (isDisabled) {
      badgeGroup.append(el('span', 'h3csb-badge h3csb-badge-disabled', 'Disabled'));
    }
    const healthClass = clip.renderStatus === 'missing' || clip.isFlagged
      ? 'h3csb-badge-danger'
      : (clip.isRendered ? 'h3csb-badge-ok' : 'h3csb-badge-warn');
    const healthLabel = clip.renderStatus === 'missing'
      ? 'Missing'
      : clip.renderStatus === 'outdated'
        ? 'Outdated'
        : clip.isFlagged
          ? 'Flagged'
          : (clip.isRendered ? 'Rendered' : 'Unrendered');
    if (pendingExtend) {
      if (!locked && !trackLocked) {
        const extBadge = el('button', 'h3csb-badge h3csb-badge-extend', pendingExtend.label);
        extBadge.type = 'button';
        extBadge.dataset.extendBadge = box.id;
        extBadge.setAttribute('aria-label', pendingExtend.ariaLabel(clip.clipNumber));
        extBadge.title = pendingExtend.title({ readOnly: false, trackLocked: false });
        extBadge.addEventListener('click', (event) => {
          event.stopPropagation?.();
          this.selectClip(clip.index, { revealInspector: false });
          editor.openExtendDialog?.(clip.index, { direction: pendingExtend.direction, anchorEl: extBadge });
        });
        badgeGroup.append(extBadge);
      } else {
        const extBadge = el('span', 'h3csb-badge h3csb-badge-extend', pendingExtend.label);
        extBadge.dataset.extendBadge = box.id;
        extBadge.title = pendingExtend.title({ readOnly: locked, trackLocked, trackLockedMessage });
        badgeGroup.append(extBadge);
      }
    }
    badgeGroup.append(el('span', `h3csb-badge ${healthClass}`, healthLabel));
    top.append(idGroup, badgeGroup);

    const metaRow = el('div', 'h3csb-card-meta');
    metaRow.append(el('span', 'h3csb-timecode', `${clip.startTimecode} · ${clip.durationSeconds}s`));
    cardHeader.append(top, metaRow);

    // Thumbnail & Inline Video Stage (no floating Play overlay)
    const stage = el('div', 'h3csb-stage');
    const frames = el('div', 'h3csb-frames');
    frames.append(
      this._buildThumbCell(clip.incomingThumb, `Clip ${clip.clipNumber} incoming frame`, 'In'),
      this._buildThumbCell(clip.outgoingThumb, `Clip ${clip.clipNumber} outgoing frame`, 'Out'),
    );
    stage.append(frames);

    let playBtn = null;
    const { file: videoFile } = videoInfo;
    if (videoFile && hasViewUrl) {
      playBtn = el('button', 'h3csb-play-btn');
      playBtn.type = 'button';
      playBtn.dataset.clipNumber = String(clip.clipNumber);
      this._updatePlayBtnLabel(playBtn, false);
      playBtn.addEventListener('click', (event) => {
        event.preventDefault?.();
        event.stopPropagation?.();
        this.selectClip(clip.index, { revealInspector: false });
        const liveCard = card.isConnected
          ? card
          : ([...(this.bodyEl.querySelectorAll?.('.h3csb-card') ?? [])].find((n) => n.dataset?.boxId === clip.id) ?? card);
        const liveStage = liveCard === card ? stage : (liveCard.querySelector?.('.h3csb-stage') ?? stage);
        const livePlayBtn = liveCard === card ? playBtn : (liveCard.querySelector?.('.h3csb-play-btn') ?? playBtn);
        this.playCardVideo(clip, liveCard, liveStage, livePlayBtn, { viaHover: false });
      });

      stage.addEventListener('mouseenter', () => {
        if (this._playingBoxId === box.id) return;
        if (stage.querySelector?.('.h3csb-video-error')) return;
        if (this._hoverTimer) clearTimeout(this._hoverTimer);
        this._hoverTimer = setTimeout(() => {
          this._hoverTimer = null;
          if (!this.active || !stage.isConnected) return;
          if (stage.querySelector?.('.h3csb-video-error')) return;
          if (this._playingBoxId && !this._playingByHover) return;
          this.playCardVideo(clip, card, stage, playBtn, { viaHover: true });
        }, 220);
        this._hoverTimer?.unref?.();
      });
      stage.addEventListener('mouseleave', () => {
        if (this._hoverTimer) {
          clearTimeout(this._hoverTimer);
          this._hoverTimer = null;
        }
        if (this._playingBoxId === box.id && this._playingByHover) {
          this.stopInlineVideo();
        }
      });
    }

    // Controls row: Play/Stop + Join selector + Reorder (← / →) + Add After / Duplicate / Delete
    const controls = el('div', 'h3csb-card-controls');
    const controlsLeft = el('div', 'h3csb-controls-left');
    if (playBtn) controlsLeft.append(playBtn);

    const joinSelect = el('select', 'h3csb-join-select');
    joinSelect.setAttribute('aria-label', `Clip ${clip.clipNumber} join mode`);
    joinSelect.dataset.clipIndex = String(clip.index);
    const opts = currentJoin === 'transition'
      ? [['continue', 'Continue'], ['transition', 'Transition'], ['cut', 'Cut'], ['new_scene', 'New Scene']]
      : JOIN_OPTIONS;
    for (const [val, lbl] of opts) {
      const opt = el('option', '', lbl);
      opt.value = val;
      if (val === 'continue' && (clip.index === 0 || stackBlocksContinue)) {
        opt.disabled = true;
      }
      joinSelect.append(opt);
    }
    joinSelect.value = currentJoin;
    joinSelect.disabled = cardLocked || clip.index === 0;
    if (trackLock.locked) joinSelect.title = trackLock.message;
    joinSelect.addEventListener('change', () => {
      if (setShotJoinMode(editor, clip.index, joinSelect.value)) {
        this.render();
      } else {
        joinSelect.value = model.joinKind(editor.state.boxes[clip.index] ?? box);
      }
    });
    controlsLeft.append(joinSelect);

    const actions = el('div', 'h3csb-action-group');
    const moveEarlierBtn = el('button', 'h3csb-icon-btn h3csb-move-earlier');
    moveEarlierBtn.type = 'button';
    decorateIcon(moveEarlierBtn, 'left', trackLock.locked ? trackLock.message : `Move Clip ${clip.clipNumber} earlier`);
    moveEarlierBtn.disabled = cardLocked || clip.index === 0;
    moveEarlierBtn.addEventListener('click', (event) => {
      event.stopPropagation?.();
      if (reorderShotInEditor(editor, clip.index, clip.index - 1)) {
        this.render();
      }
    });

    const moveLaterBtn = el('button', 'h3csb-icon-btn h3csb-move-later');
    moveLaterBtn.type = 'button';
    decorateIcon(moveLaterBtn, 'right', trackLock.locked ? trackLock.message : `Move Clip ${clip.clipNumber} later`);
    moveLaterBtn.disabled = cardLocked || clip.index >= totalClips - 1;
    moveLaterBtn.addEventListener('click', (event) => {
      event.stopPropagation?.();
      if (reorderShotInEditor(editor, clip.index, clip.index + 1)) {
        this.render();
      }
    });

    const addAfterBtn = el('button', 'h3csb-icon-btn h3csb-add-after');
    addAfterBtn.type = 'button';
    decorateIcon(addAfterBtn, 'plus', trackLock.locked ? trackLock.message : `Add clip after Clip ${clip.clipNumber}`);
    addAfterBtn.disabled = cardLocked;
    addAfterBtn.addEventListener('click', (event) => {
      event.stopPropagation?.();
      this.addClipAfter(clip.index);
    });

    const dupBtn = el('button', 'h3csb-icon-btn h3csb-duplicate');
    dupBtn.type = 'button';
    decorateIcon(dupBtn, 'duplicate', trackLock.locked ? trackLock.message : `Duplicate Clip ${clip.clipNumber}`);
    dupBtn.disabled = cardLocked;
    dupBtn.addEventListener('click', (event) => {
      event.stopPropagation?.();
      this.duplicateClip(clip.index);
    });

    const delBtn = el('button', 'h3csb-icon-btn is-danger h3csb-delete');
    delBtn.type = 'button';
    decorateIcon(delBtn, 'trash', trackLock.locked ? trackLock.message : `Delete Clip ${clip.clipNumber}`);
    delBtn.disabled = cardLocked;
    delBtn.addEventListener('click', (event) => {
      event.stopPropagation?.();
      this.deleteClip(clip.index);
    });

    const extendAllowed = isRendered && (headElig.allowed || tailElig.allowed);
    const defaultExtendDir = pendingExtend?.direction ?? (tailElig.allowed ? 'tail' : 'head');
    const defaultExtendElig = defaultExtendDir === 'head' ? headElig : tailElig;

    const extendBtn = el('button', 'h3csb-extend-btn');
    extendBtn.type = 'button';
    extendBtn.dataset.extendClip = box.id;
    extendBtn.setAttribute('aria-haspopup', 'dialog');
    extendBtn.setAttribute('aria-label', `Extend Clip ${clip.clipNumber}`);
    extendBtn.disabled = locked || trackLocked || !extendAllowed;
    extendBtn.title = formatExtendButtonTooltip(defaultExtendDir, defaultExtendElig, {
      readOnly: locked,
      trackLocked,
      trackLockedMessage,
      isRendered,
    });
    extendBtn.append(icon('wand'), el('span', '', 'Extend'));
    extendBtn.addEventListener('click', (event) => {
      event.stopPropagation?.();
      if (extendBtn.disabled) return;
      this.selectClip(clip.index, { revealInspector: false });
      editor.openExtendDialog?.(clip.index, { direction: defaultExtendDir, anchorEl: extendBtn });
    });

    actions.append(moveEarlierBtn, moveLaterBtn, addAfterBtn, dupBtn, delBtn);
    controlsLeft.append(extendBtn);
    controls.append(controlsLeft, actions);

    // Cast pills
    const castRow = el('div', 'h3csb-cast-row');
    for (const pill of clip.castPills) {
      const text = pill.lookLabel ? `${pill.name} · ${pill.lookLabel}` : pill.name;
      const cls = pill.kind === 'place' ? 'h3csb-cast-pill is-place' : 'h3csb-cast-pill';
      castRow.append(el('span', cls, text));
    }

    // Inline prompt area with structured prompt_spec protection
    const promptWrap = el('div', 'h3csb-prompt-wrap');
    if (box.prompt_spec) {
      const specBox = el('div', 'h3csb-structured-box');
      const specHead = el('div', 'h3csb-structured-head');
      specHead.append(el('span', 'h3csb-badge h3csb-badge-structured', PROMPT_MODE_LABELS.structured));
      const specSummary = el('p', 'h3csb-structured-summary', clip.promptSummary || 'Structured prompt sections configured.');
      const specActions = el('div', 'h3csb-structured-actions');

      const inspectBtn = el('button', 'h3csb-icon-btn h3csb-inspect-structured', 'Edit in Inspector');
      inspectBtn.type = 'button';
      inspectBtn.addEventListener('click', (event) => {
        event.stopPropagation?.();
        this.selectClip(clip.index, { revealInspector: true });
      });

      const flattenBtn = el('button', 'h3csb-icon-btn h3csb-flatten-structured', 'Flatten to Raw Text');
      flattenBtn.type = 'button';
      flattenBtn.disabled = cardLocked;
      if (trackLock.locked) flattenBtn.title = trackLock.message;
      flattenBtn.addEventListener('click', (event) => {
        event.stopPropagation?.();
        this.requestFlattenPromptSpec(clip.index, flattenBtn);
      });

      specActions.append(inspectBtn, flattenBtn);
      specBox.append(specHead, specSummary, specActions);
      promptWrap.append(specBox);
    } else {
      const textarea = el('textarea', 'h3csb-prompt-input');
      textarea.rows = 3;
      textarea.value = String(box.prompt ?? '');
      textarea.dataset.boxId = clip.id;
      textarea.dataset.clipIndex = String(clip.index);
      textarea.placeholder = 'Describe what happens in this shot…';
      textarea.setAttribute('aria-label', `Clip ${clip.clipNumber} prompt`);
      textarea.disabled = cardLocked;
      if (trackLock.locked) textarea.title = trackLock.message;

      textarea.addEventListener('focus', () => {
        this._editingPromptBoxId = clip.id;
        this.selectClip(clip.index, { revealInspector: false });
      });
      textarea.addEventListener('input', () => {
        const liveBox = editor.state?.boxes?.find((b) => b.id === clip.id);
        if (!liveBox || liveBox.prompt_spec) return;
        if (isEditorMutationLocked(editor, liveBox)) {
          textarea.value = String(liveBox.prompt ?? '');
          notifyShotTrackLocked(editor, isShotTrackLocked(editor, liveBox));
          return;
        }
        if (liveBox.prompt === textarea.value) return;
        liveBox.prompt = textarea.value;
        model.markDownstreamOutdated(editor.state, liveBox.id);
        editor.typed?.();
      });
      textarea.addEventListener('change', () => {
        const liveBox = editor.state?.boxes?.find((b) => b.id === clip.id);
        if (!liveBox || liveBox.prompt_spec) return;
        if (isEditorMutationLocked(editor, liveBox)) {
          textarea.value = String(liveBox.prompt ?? '');
          notifyShotTrackLocked(editor, isShotTrackLocked(editor, liveBox));
          return;
        }
        editor.host?.undoStep?.();
        liveBox.prompt = textarea.value;
        model.markDownstreamOutdated(editor.state, liveBox.id);
        editor.commit();
        editor.host?.undoStep?.();
      });
      textarea.addEventListener('blur', () => {
        if (this._editingPromptBoxId === clip.id) {
          this._editingPromptBoxId = null;
        }
        editor.flushTyping?.();
      });
      promptWrap.append(textarea);
    }

    card.append(cardHeader, stage, controls);
    if (clip.castPills.length) card.append(castRow);
    card.append(promptWrap);

    if (clip.telemetry.allWarnings.length) {
      const warnText = clip.telemetry.allWarnings[0]
        + (clip.telemetry.allWarnings.length > 1 ? ` (+${clip.telemetry.allWarnings.length - 1} more)` : '');
      card.append(el('p', 'h3csb-warnings', warnText));
    }

    return card;
  }

  _buildThumbCell(thumb, altText, shortLabel) {
    const cell = el('div', 'h3csb-thumb');
    const safeSrc = sanitizeReportImageSrc(thumb?.url ?? '');
    if (safeSrc) {
      const img = el('img');
      img.src = safeSrc;
      img.alt = altText;
      img.loading = 'lazy';
      img.decoding = 'async';
      img.draggable = false;
      img.addEventListener('error', () => {
        cell.replaceChildren(
          el('div', 'h3csb-thumb-fallback', thumb?.fallbackText || 'Frame unavailable'),
          el('span', 'h3csb-thumb-label', shortLabel),
        );
      });
      cell.append(img);
    } else {
      cell.append(el('div', 'h3csb-thumb-fallback', thumb?.fallbackText || 'Unrendered'));
    }
    cell.append(el('span', 'h3csb-thumb-label', shortLabel));
    return cell;
  }

  destroy() {
    this._closeColorPopover();
    this.stopInlineVideo();
    this._cachedEditor = null;
    this._sceneCache.clear();
    this._cardCache.clear();
    this._videoErrorStages.clear();
    this.active = false;
  }
}
