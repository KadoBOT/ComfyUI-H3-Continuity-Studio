// NLE Pro Shuttle, Cut-Jump, Incoming Seam-Loop (`P`), and Unified Keyboard Shortcuts & Command Palette (`?` / `Ctrl+/`).
// Pure DOM + timeline model helpers with capture-phase dialog keyboard isolation so `Escape` never closes Studio underneath.
import { ensureThemeStyle } from './h3c_theme.mjs?v=51de5e61ad5a';
import { createModalFocusManager } from './h3c_focus_trap.mjs?v=b350e23a78be';
import { wireRadioGroup } from './h3c_a11y.mjs?v=07682f0adb7b';
import { setText } from './h3c_dom.mjs?v=59dbfd6fe908';
import { icon } from './h3c_icons.mjs?v=9c4c93a4ede6';
import { exportedVideo, videoClock, videoExport, videoSeconds } from './h3c_partial_video.mjs?v=518cf47e3c98';
import { AUDIO_VOLUME_KEYFRAMES_MAX, FPS, clipColorGrade, totalFrames, visibleFrames } from './h3c_timeline_model.mjs?v=8d5e03757ae6';
import { canGenerativeExtend } from './h3c_generative_extend.mjs?v=e098faf23532';
import { addAudioClipKeyframeAtPlayhead, commitAudioMixEdit, highlightAudioKeyframeNode } from './h3c_audio_mix_overlay.mjs?v=0d01e80ddddb';
import * as tracks from './h3c_tracks.mjs?v=9ff01949afc2';
import {
  DEFAULT_KEYMAP,
  KEYMAP_PRESETS,
  KEYMAP_PRESET_OPTIONS,
  SHORTCUT_MODE_OPTIONS,
  bindingFromKeyboardEvent,
  exportKeymapJson,
  findBindingConflicts,
  formatActionCombos,
  formatBindingKeys,
  formatShortcutHint,
  formatShortcutItemKeys,
  getEffectiveBinding,
  hasCustomOverrides,
  loadShortcutPrefs,
  matchesActionShortcut,
  matchesCharacterShortcut,
  normalizePresetId,
  normalizeShortcutMode,
  parseKeymapJson,
  resolvePrefsInput,
  saveShortcutPrefs,
  shortcutsDialogNote,
} from './h3c_shortcuts.mjs?v=2b57540a84a1';

const STYLE_ID = 'h3c-shortcuts-modal-style';
export const DEFAULT_SEAM_LOOP_LEAD_SEC = 1.5;

export const SHORTCUT_CATEGORIES = [
  'Playback & Shuttle',
  'Seam & Continuity',
  'Editing & Patches',
  'Project & View',
];

export const TAKE_COMPARE_CATEGORIES = [
  'Take Compare Playback',
  'Take Compare View & Marking',
];

const CSS = `
.h3c-shortcuts-dialog {
  width: min(740px, calc(100vw - 24px));
  max-height: min(680px, calc(100dvh - 32px));
  margin: auto;
  padding: 0;
  border: 1px solid var(--h3c-border-strong);
  border-radius: var(--h3c-dialog-radius);
  background: var(--h3c-surface);
  color: var(--h3c-text);
  font: 13px/1.45 system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  box-shadow: var(--h3c-dialog-shadow);
  overflow: hidden;
}
.h3c-shortcuts-dialog[open] {
  display: flex;
  flex-direction: column;
}
.h3c-shortcuts-dialog::backdrop {
  background: var(--h3c-backdrop);
  backdrop-filter: var(--h3c-backdrop-blur);
}
.h3c-shortcuts-dialog * {
  box-sizing: border-box;
}
.h3c-shortcuts-dialog [hidden] {
  display: none !important;
}
.h3c-shortcuts-dialog .h3cx-shortcuts-header {
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 8px;
  padding: 12px 14px 10px;
  background: var(--h3c-surface-low);
  border-bottom: 1px solid var(--h3c-border);
  flex: 0 0 auto;
}
.h3c-shortcuts-dialog *,
.h3c-shortcuts-dialog *::before,
.h3c-shortcuts-dialog *::after {
  box-sizing: border-box;
}
.h3c-shortcuts-dialog .h3cx-shortcuts-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  min-width: 0;
  max-width: 100%;
}
.h3c-shortcuts-dialog .h3cx-shortcuts-head-actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin-left: auto;
  flex-wrap: wrap;
  max-width: 100%;
  min-width: 0;
}
.h3c-shortcuts-dialog .h3c-sc-header-btn {
  min-height: 26px;
  padding: 3px 9px;
  border: 1px solid var(--h3c-border-strong);
  border-radius: var(--h3c-control-radius);
  background: var(--h3b-bg);
  color: var(--h3c-text);
  font-size: 11px;
  font-weight: 500;
  cursor: pointer;
  white-space: nowrap;
}
.h3c-shortcuts-dialog .h3c-sc-header-btn:hover:not(:disabled) {
  background: var(--h3b-hover);
  border-color: var(--h3b-hover-line);
  color: var(--h3c-text-strong);
}
.h3c-shortcuts-dialog .h3c-sc-header-btn:disabled {
  opacity: .45;
  cursor: default;
}
.h3c-shortcuts-dialog .h3c-sc-header-btn:focus-visible {
  outline: var(--h3c-focus-width) solid var(--h3c-focus-color);
  outline-offset: var(--h3c-focus-offset);
}
.h3c-shortcuts-dialog .h3c-sc-controls-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px 12px;
  flex-wrap: wrap;
  min-width: 0;
  max-width: 100%;
}
.h3c-shortcuts-dialog .h3c-sc-preset-wrap {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  min-width: 0;
  max-width: 100%;
}
.h3c-shortcuts-dialog .h3c-sc-preset-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--h3c-text-muted);
}
.h3c-shortcuts-dialog .h3c-sc-preset-select {
  min-height: 28px;
  max-width: 100%;
  padding: 3px 24px 3px 9px;
  border: 1px solid var(--h3c-border-control);
  border-radius: var(--h3c-control-radius);
  background: var(--h3c-surface-recessed);
  color: var(--h3c-text-strong);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
}
.h3c-shortcuts-dialog .h3c-sc-preset-select:focus-visible {
  border-color: var(--h3c-focus-color);
  outline: var(--h3c-focus-width) solid var(--h3c-focus-color);
  outline-offset: var(--h3c-focus-offset);
}
.h3c-shortcuts-dialog .h3c-sc-scope-tabs {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding: 2px;
  border-radius: var(--h3c-control-radius);
  background: var(--h3c-surface-recessed);
  border: 1px solid var(--h3c-border);
}
.h3c-shortcuts-dialog .h3c-sc-scope-tab {
  min-height: 26px;
  padding: 3px 10px;
  border: 1px solid transparent;
  border-radius: 4px;
  background: transparent;
  color: var(--h3c-text-muted);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  white-space: nowrap;
}
.h3c-shortcuts-dialog .h3c-sc-scope-tab:hover:not([aria-selected="true"]) {
  color: var(--h3c-text-strong);
  background: var(--h3c-surface-hover);
}
.h3c-shortcuts-dialog .h3c-sc-scope-tab[aria-selected="true"] {
  background: var(--h3b-accent);
  border-color: var(--h3b-accent-line);
  color: var(--h3c-text-on-accent);
  font-weight: 600;
}
.h3c-shortcuts-dialog .h3c-sc-scope-tab:focus-visible {
  outline: var(--h3c-focus-width) solid var(--h3c-focus-color);
  outline-offset: var(--h3c-focus-offset);
}
.h3c-shortcuts-dialog .h3c-sc-live-status {
  margin: 0;
  font-size: 11px;
  color: var(--h3c-accent-muted);
  line-height: 1.3;
}
.h3c-shortcuts-dialog .h3c-sc-live-status.is-error {
  color: var(--h3c-danger-text);
}
.h3c-shortcuts-dialog .h3cx-shortcuts-mode {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px 12px;
  flex-wrap: wrap;
}
.h3c-shortcuts-dialog .h3cx-shortcuts-mode-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--h3c-text-muted);
}
.h3c-shortcuts-dialog .h3cx-shortcuts-mode-group {
  display: inline-flex;
  align-items: center;
  gap: var(--h3c-target-gap, 4px);
  padding: 2px;
  border-radius: var(--h3c-control-radius);
  background: var(--h3c-surface-recessed);
  border: 1px solid var(--h3c-border);
  flex-wrap: wrap;
}
.h3c-shortcuts-dialog .h3cx-shortcuts-mode-btn {
  min-height: 26px;
  padding: 3px 9px;
  border: 1px solid transparent;
  border-radius: 4px;
  background: transparent;
  color: var(--h3c-text-muted);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
}
.h3c-shortcuts-dialog .h3cx-shortcuts-mode-btn:hover:not(:disabled) {
  color: var(--h3c-text-strong);
  background: var(--h3c-surface-hover);
}
.h3c-shortcuts-dialog .h3cx-shortcuts-mode-btn[aria-checked="true"] {
  background: var(--h3b-pressed);
  border-color: var(--h3c-state-active-border);
  color: var(--h3c-accent-text);
  font-weight: 600;
}
.h3c-shortcuts-dialog .h3cx-shortcuts-mode-btn:focus-visible {
  outline: var(--h3c-focus-width) solid var(--h3c-focus-color);
  outline-offset: var(--h3c-focus-offset);
}
.h3c-shortcuts-dialog .h3cx-note {
  margin: 0;
  font-size: 12px;
  color: var(--h3c-text-muted);
  line-height: 1.35;
}
.h3c-sc-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 0 0 auto;
}
.h3c-sc-search-wrap {
  position: relative;
  display: flex;
  align-items: center;
  flex: 1 1 auto;
  min-width: 0;
}
.h3c-sc-search-icon {
  position: absolute;
  left: 9px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--h3c-icon-muted);
  pointer-events: none;
}
.h3c-sc-search-icon svg {
  width: 15px;
  height: 15px;
}
.h3c-sc-search {
  flex: 1 1 auto;
  width: 100%;
  min-width: 0;
  min-height: 32px;
  padding: 5px 32px 5px 30px;
  border: 1px solid var(--h3c-border-control);
  border-radius: var(--h3c-control-radius);
  background: var(--h3c-surface-recessed);
  color: var(--h3c-text-strong);
  font: 13px/1.35 system-ui, sans-serif;
}
.h3c-sc-search:focus-visible {
  border-color: var(--h3c-focus-color);
  outline: var(--h3c-focus-width) solid var(--h3c-focus-color);
  outline-offset: var(--h3c-focus-offset);
}
.h3c-sc-search::placeholder {
  color: var(--h3c-placeholder);
}
.h3c-sc-search-clear {
  position: absolute;
  right: 4px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: var(--h3c-target-min, 24px);
  min-height: var(--h3c-target-min, 24px);
  width: var(--h3c-target-min, 24px);
  height: var(--h3c-target-min, 24px);
  padding: 0;
  border: 1px solid transparent;
  border-radius: 4px;
  background: transparent;
  color: var(--h3c-text-muted);
  font-size: 15px;
  line-height: 1;
  cursor: pointer;
}
.h3c-sc-search-clear:hover:not(:disabled) {
  background: var(--h3c-surface-hover);
  color: var(--h3c-text-strong);
}
.h3c-sc-search-clear:focus-visible {
  outline: var(--h3c-focus-width) solid var(--h3c-focus-color);
  outline-offset: var(--h3c-focus-offset);
}
.h3c-sc-body {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  padding: 8px 12px 12px;
}
.h3c-sc-body:focus-visible {
  outline: var(--h3c-focus-width) solid var(--h3c-focus-color);
  outline-offset: var(--h3c-focus-offset-inset);
}
.h3c-sc-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 10px 16px;
  align-items: start;
}
@media (min-width: 900px) {
  .h3c-shortcuts-dialog[open] {
    width: min(920px, calc(100vw - 24px));
  }
  .h3c-sc-grid:not(.is-filtered) {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (max-height: 440px) {
  .h3c-shortcuts-dialog[open] {
    overflow-y: auto;
  }
  .h3c-sc-body {
    overflow-y: visible;
    flex: 0 0 auto;
  }
}
.h3c-sc-group {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}
.h3c-sc-group-title {
  margin: 0;
  padding: 4px 8px 3px;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: .03em;
  color: var(--h3c-text-muted);
}
.h3c-sc-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.h3c-sc-list-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
  border-radius: var(--h3c-control-radius);
}
.h3c-sc-list-item.is-capturing,
.h3c-sc-list-item.has-conflict {
  background: var(--h3c-accent-surface);
  border-left: 2px solid var(--h3b-accent-line);
  padding: 2px 4px 6px 4px;
}
.h3c-shortcuts-dialog .h3c-sc-item,
.h3c-shortcuts-dialog .h3c-sc-item.h3cx-shortcuts-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  width: 100%;
  min-width: 0;
  min-height: 30px;
  padding: 4px 8px;
  border: 1px solid transparent;
  border-radius: var(--h3c-control-radius);
  background: transparent;
  color: var(--h3c-text);
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition: background-color .1s, border-color .1s;
}
.h3c-sc-item.is-command-disabled {
  cursor: default;
}
.h3c-sc-item.is-command-disabled .h3c-sc-item-main {
  opacity: .58;
}
.h3c-sc-item-controls {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex: 0 0 auto;
  flex-wrap: wrap;
  justify-content: flex-end;
}
.h3c-sc-keycap-btn {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
  max-width: 100%;
  min-height: 24px;
  padding: 2px 6px;
  border: 1px solid var(--h3c-border-strong);
  border-radius: 4px;
  background: var(--h3c-surface-recessed);
  color: var(--h3c-accent-text);
  font: 600 11px/1 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  cursor: pointer;
}
.h3c-sc-keycap-btn:hover:not(:disabled) {
  border-color: var(--h3c-state-active-border);
  background: var(--h3c-surface-hover);
}
.h3c-sc-keycap-btn:focus-visible {
  outline: var(--h3c-focus-width) solid var(--h3c-focus-color);
  outline-offset: var(--h3c-focus-offset);
}
.h3c-sc-keycap-btn.is-capturing {
  border-color: var(--h3b-accent-line);
  background: var(--h3b-pressed);
  color: var(--h3c-text-on-accent);
}
.h3c-sc-keycap-btn.is-customized {
  border-color: var(--h3b-accent-line);
}
.h3c-sc-keycap-btn.is-unbound {
  color: var(--h3c-text-muted);
  border-style: dashed;
}
.h3c-sc-keycap-btn:disabled {
  cursor: default;
  opacity: .75;
}
.h3c-sc-reset-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 24px;
  min-height: 24px;
  width: 24px;
  height: 24px;
  padding: 0;
  border: 1px solid transparent;
  border-radius: 4px;
  background: transparent;
  color: var(--h3c-text-muted);
  cursor: pointer;
}
.h3c-sc-reset-btn svg {
  width: 14px;
  height: 14px;
}
.h3c-sc-reset-btn:hover {
  background: var(--h3c-surface-hover);
  color: var(--h3c-text-strong);
  border-color: var(--h3c-border-strong);
}
.h3c-sc-reset-btn:focus-visible {
  outline: var(--h3c-focus-width) solid var(--h3c-focus-color);
  outline-offset: var(--h3c-focus-offset);
}
.h3c-sc-conflict {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  margin: 0 4px;
  padding: 6px 8px;
  border: 1px solid var(--h3c-warning-border);
  border-radius: var(--h3c-control-radius);
  background: var(--h3c-warning-surface);
  color: var(--h3c-warning-text);
  font-size: 12px;
}
.h3c-sc-conflict-msg {
  flex: 1 1 180px;
  min-width: 0;
  line-height: 1.3;
}
.h3c-sc-conflict-actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex: 0 0 auto;
}
.h3c-sc-conflict-btn {
  min-height: 24px;
  padding: 2px 8px;
  border: 1px solid var(--h3c-border-strong);
  border-radius: 4px;
  background: var(--h3b-bg);
  color: var(--h3c-text);
  font-size: 11px;
  font-weight: 500;
  cursor: pointer;
}
.h3c-sc-conflict-btn:hover {
  background: var(--h3b-hover);
  color: var(--h3c-text-strong);
}
.h3c-sc-conflict-btn.is-primary {
  background: var(--h3b-accent);
  border-color: var(--h3b-accent-line);
  color: var(--h3c-text-on-accent);
}
.h3c-sc-conflict-btn.is-primary:hover {
  background: var(--h3b-accent-hover);
}
.h3c-sc-conflict-btn:focus-visible {
  outline: var(--h3c-focus-width) solid var(--h3c-focus-color);
  outline-offset: var(--h3c-focus-offset);
}
.h3c-sc-item:hover:not(:disabled),
.h3c-sc-item.is-active:not(:disabled) {
  background: var(--h3b-pressed);
  border-color: var(--h3c-state-active-border);
  color: var(--h3c-text-strong);
}
.h3c-sc-item.is-active:disabled {
  background: var(--h3c-surface-elevated);
  border-color: var(--h3c-border-strong);
}
.h3c-sc-item:focus-visible {
  outline: var(--h3c-focus-width) solid var(--h3c-focus-color);
  outline-offset: var(--h3c-focus-offset-inset);
}
.h3c-sc-item:disabled {
  opacity: .55;
  cursor: default;
}
.h3c-sc-item.is-disabled .h3c-sc-item-label {
  color: var(--h3c-text-muted);
}
.h3c-sc-item-main {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
  flex: 1 1 auto;
  padding: 0;
  border: 0;
  background: transparent;
  color: inherit;
  text-align: left;
  font: inherit;
  cursor: pointer;
}
.h3c-sc-item-main:disabled {
  cursor: default;
}
.h3c-sc-item-main:focus-visible {
  outline: var(--h3c-focus-width) solid var(--h3c-focus-color);
  outline-offset: 2px;
  border-radius: 3px;
}
.h3c-sc-item-label {
  font-size: 13px;
  font-weight: 500;
  line-height: 1.3;
}
.h3c-sc-item-desc {
  font-size: 11px;
  color: var(--h3c-text-muted);
  line-height: 1.25;
}
.h3c-sc-item-reason {
  font-size: 11px;
  color: var(--h3c-warning-text);
  line-height: 1.25;
}
.h3c-sc-keys {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex: 0 0 auto;
  flex-wrap: wrap;
  justify-content: flex-end;
}
.h3c-sc-kbd {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 22px;
  height: 22px;
  padding: 0 6px;
  border: 1px solid var(--h3c-border-strong);
  border-bottom-width: 2px;
  border-radius: 4px;
  background: var(--h3c-surface-recessed);
  color: var(--h3c-accent-text);
  font: 600 11px/1 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  white-space: nowrap;
}
.h3c-sc-off {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border-radius: 4px;
  border: 1px solid var(--h3c-border);
  background: var(--h3c-surface-recessed);
  color: var(--h3c-text-muted);
  font-size: 11px;
  font-weight: 500;
}
.h3c-sc-key-or {
  font-size: 11px;
  color: var(--h3c-text-muted);
}
.h3c-sc-empty {
  margin: 0;
  padding: 24px 12px;
  text-align: center;
  color: var(--h3c-text-muted);
  font-size: 13px;
}
.h3c-sc-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  padding: 8px 14px;
  background: var(--h3c-surface-low);
  border-top: 1px solid var(--h3c-border);
  color: var(--h3c-text-muted);
  font-size: 11px;
  flex: 0 0 auto;
}
.h3c-sc-foot-hints {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
@media (max-height: 500px) {
  .h3c-shortcuts-dialog .h3c-dialog-head.h3cx-shortcuts-header {
    gap: 4px;
    padding: 6px 12px;
  }
  .h3c-shortcuts-dialog .h3cx-shortcuts-mode {
    margin: 0;
    padding: 3px 8px;
  }
  .h3c-shortcuts-dialog .h3cx-note {
    display: none;
  }
  .h3c-shortcuts-dialog .h3c-sc-foot {
    padding: 5px 12px;
  }
}
@media (max-width: 560px) {
  .h3c-shortcuts-dialog .h3c-dialog-head.h3cx-shortcuts-header {
    gap: 3px;
    padding: 5px 10px;
  }
  .h3c-shortcuts-dialog .h3cx-shortcuts-head {
    gap: 3px 6px;
    margin-bottom: 0;
  }
  .h3c-shortcuts-dialog .h3cx-shortcuts-head .h3c-dialog-title {
    font-size: 14px;
    line-height: 1.2;
  }
  .h3c-shortcuts-dialog .h3cx-shortcuts-head-actions {
    gap: 4px;
    margin-left: 0;
  }
  .h3c-shortcuts-dialog .h3c-sc-header-btn {
    min-height: var(--h3c-target-min, 24px);
    padding: 2px 6px;
    font-size: 10px;
  }
  .h3c-shortcuts-dialog .h3c-sc-controls-row {
    gap: 4px 6px;
  }
  .h3c-shortcuts-dialog .h3c-sc-preset-wrap {
    gap: 4px;
  }
  .h3c-shortcuts-dialog .h3c-sc-preset-label,
  .h3c-shortcuts-dialog .h3cx-shortcuts-mode-label {
    position: absolute;
    width: 1px;
    height: 1px;
    padding: 0;
    margin: -1px;
    overflow: hidden;
    clip: rect(0, 0, 0, 0);
    white-space: nowrap;
    border: 0;
  }
  .h3c-shortcuts-dialog .h3c-sc-preset-select {
    min-height: var(--h3c-target-min, 24px);
    padding: 2px 18px 2px 6px;
    font-size: 11px;
  }
  .h3c-shortcuts-dialog .h3c-sc-scope-tabs {
    max-width: 100%;
  }
  .h3c-shortcuts-dialog .h3c-sc-scope-tab {
    min-height: var(--h3c-target-min, 24px);
    padding: 2px 7px;
    font-size: 11px;
  }
  .h3c-shortcuts-dialog .h3cx-shortcuts-mode {
    margin: 0;
    padding: 0;
    border: 0;
    background: transparent;
    gap: 4px;
  }
  .h3c-shortcuts-dialog .h3cx-shortcuts-mode-group {
    gap: 3px;
    max-width: 100%;
  }
  .h3c-shortcuts-dialog .h3cx-shortcuts-mode-btn {
    min-height: var(--h3c-target-min, 24px);
    padding: 2px 7px;
    font-size: 11px;
  }
  .h3c-shortcuts-dialog .h3cx-note {
    display: none;
  }
  .h3c-shortcuts-dialog .h3c-sc-head {
    gap: 6px;
    flex-wrap: wrap;
  }
  .h3c-shortcuts-dialog .h3c-sc-search {
    min-height: 28px;
    padding: 4px 28px 4px 26px;
    font-size: 12px;
  }
  .h3c-shortcuts-dialog .h3c-dialog-body.h3cx-shortcuts-body {
    padding: 6px 10px 10px;
  }
  .h3c-shortcuts-dialog .h3c-sc-item,
  .h3c-shortcuts-dialog .h3c-sc-item.h3cx-shortcuts-row {
    flex-direction: column;
    align-items: flex-start;
    gap: 4px;
    padding: 6px 8px;
  }
  .h3c-shortcuts-dialog .h3c-sc-item-main {
    width: 100%;
    flex: 0 0 auto;
  }
  .h3c-shortcuts-dialog .h3c-sc-keys {
    width: 100%;
    justify-content: flex-start;
  }
  .h3c-shortcuts-dialog .h3c-sc-foot {
    padding: 6px 10px;
    gap: 4px 8px;
  }
}
`;

function injectStyle() {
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

function clamp(value, min, max) {
  return Math.max(min, Math.min(max, value));
}

function isDialogOpen(node) {
  if (!node || typeof node !== 'object') return false;
  if (typeof node.open === 'boolean') return node.open;
  if (typeof node.getAttribute === 'function' && node.getAttribute('open') !== null) return true;
  return false;
}

function treeHasOpenModal(root, studioRoot, selfDialog, ignoreNodes = null) {
  if (!root || typeof root !== 'object') return false;
  const stack = [root];
  const visited = new Set();
  while (stack.length) {
    const node = stack.pop();
    if (!node || typeof node !== 'object' || visited.has(node)) continue;
    visited.add(node);
    if (node !== studioRoot && node !== selfDialog && !node.classList?.contains?.('h3cx-studio') && !ignoreNodes?.has?.(node)) {
      const tag = String(node.tagName || '').toUpperCase();
      if (tag === 'DIALOG') {
        if (isDialogOpen(node)) return true;
      } else {
        const ariaModal = typeof node.getAttribute === 'function' ? node.getAttribute('aria-modal') : null;
        if (ariaModal === 'true' && !node.hidden) return true;
      }
    }
    const children = node.children ?? node.childNodes;
    if (Array.isArray(children)) {
      for (let i = children.length - 1; i >= 0; i -= 1) stack.push(children[i]);
    }
  }
  return false;
}

/**
 * Returns true whenever another modal `<dialog>` or `[aria-modal="true"]` overlay
 * (besides Studio's own `.h3cx-studio` shell) is currently open.
 */
export function hasOpenOverlayModal(studio, event = null, { ignoreNodes = null } = {}) {
  if (studio?.shortcutsModal?.isOpen) return true;
  if (studio?.libraryManager?.isOpen) return true;
  if (studio?.newProjectDialog?.open || studio?.historyDialog?.open || studio?.projectErrorDialog?.open) return true;
  if (studio?.host?.editor?.stillBatch?.dialog?.open) return true;

  const studioRoot = studio?.root ?? null;
  const selfDialog = studio?.shortcutsModal?.dialog ?? null;

  let cur = event?.target ?? null;
  while (cur && typeof cur === 'object') {
    if (cur !== studioRoot && cur !== selfDialog && !cur.classList?.contains?.('h3cx-studio') && !ignoreNodes?.has?.(cur)) {
      const tag = String(cur.tagName || '').toUpperCase();
      if (tag === 'DIALOG') {
        if (isDialogOpen(cur)) return true;
      } else {
        const ariaModal = typeof cur.getAttribute === 'function' ? cur.getAttribute('aria-modal') : null;
        if (ariaModal === 'true' && !cur.hidden) return true;
      }
    }
    cur = cur.parentNode;
  }

  if (typeof document !== 'undefined') {
    try {
      const lightbox = document.querySelector?.('dialog.h3cr-lightbox[open]');
      if (lightbox && lightbox !== selfDialog && isDialogOpen(lightbox)) return true;
      const anyDialog = document.querySelector?.('dialog[open]');
      if (anyDialog && anyDialog !== selfDialog && isDialogOpen(anyDialog)) return true;
    } catch { /* ignore custom fake_dom selector limitations */ }
    if (treeHasOpenModal(document.body, studioRoot, selfDialog, ignoreNodes)) return true;
    if (studioRoot && studioRoot.parentNode !== document.body && treeHasOpenModal(studioRoot, studioRoot, selfDialog, ignoreNodes)) {
      return true;
    }
  }
  return false;
}

export function sequenceTotalFrames(state) {
  if (!Array.isArray(state?.boxes) || state.boxes.length === 0) return 0;
  const dur = (_box, idx) => visibleFrames(state, idx);
  return tracks.enabled(state) ? tracks.durationFrames(state, dur) : totalFrames(state);
}

/**
 * Collects sorted, deduplicated integer timeline frame stops for clip cuts, active edit-bridge
 * edges, multi-track cutaways/overlap switches, and sequence start/end, paired with the clip
 * `boxIndex` to select when landing on that boundary.
 */
export function collectCutAndBridgeStops(state, { preferredTrack = null } = {}) {
  const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
  if (!boxes.length) return [];

  const durationFn = (_box, idx) => visibleFrames(state, idx);
  const trackIndex = tracks.buildIndex(state, durationFn);
  const placements = trackIndex.placements;
  const isTracks = tracks.enabled(state);
  const maxFrame = isTracks ? trackIndex.durationFrames : totalFrames(state);

  // Candidate entries keyed by integer frame, keeping the highest-priority target for selection.
  // Priority: 4 = clip-start on preferredTrack, 3 = clip-start, 2 = bridge / overlap-switch, 1 = covering clip / clip-end.
  const byFrame = new Map();
  const put = (rawFrame, candidate) => {
    if (!Number.isFinite(rawFrame)) return;
    const frame = clamp(Math.round(rawFrame), 0, maxFrame);
    const prev = byFrame.get(frame);
    if (!prev || candidate.priority > prev.priority) {
      byFrame.set(frame, { ...candidate, frame });
    }
  };

  for (let i = 0; i < boxes.length; i += 1) {
    const p = placements[i];
    if (!p) continue;
    const box = boxes[i];
    const onPreferred = Boolean(preferredTrack && p.track === preferredTrack);
    put(p.start, {
      boxIndex: i,
      boxId: box.id,
      kind: 'clip-start',
      bridgeBefore: null,
      priority: onPreferred ? 4 : 3,
    });
  }

  for (const bridge of Array.isArray(state?.bridges) ? state.bridges : []) {
    if (!bridge || !bridge.before || bridge.bypass === true) continue;
    const bMode = bridge.mode ?? 'insert';
    if (bMode === 'replace') continue;
    const targetIdx = trackIndex.indexById.get(bridge.before);
    if (targetIdx == null) continue;
    const seamFrame = trackIndex.startById.get(bridge.before) ?? 0;
    if (bMode === 'edit') {
      const left = Math.max(0, Math.round(Number(bridge.left) || 0));
      const right = Math.max(0, Math.round(Number(bridge.right) || 0));
      const afterP = placements[targetIdx];
      const maxRight = afterP ? afterP.end : maxFrame;
      if (left > 0) {
        put(Math.max(0, seamFrame - left), {
          boxIndex: targetIdx,
          boxId: bridge.before,
          kind: 'bridge-start',
          bridgeBefore: bridge.before,
          priority: 2.5,
        });
      }
      put(seamFrame, {
        boxIndex: targetIdx,
        boxId: bridge.before,
        kind: 'bridge-seam',
        bridgeBefore: bridge.before,
        priority: 3.5,
      });
      if (right > 0) {
        put(Math.min(maxRight, seamFrame + right), {
          boxIndex: targetIdx,
          boxId: bridge.before,
          kind: 'bridge-end',
          bridgeBefore: bridge.before,
          priority: 2.5,
        });
      }
    } else {
      put(seamFrame, {
        boxIndex: targetIdx,
        boxId: bridge.before,
        kind: 'bridge-seam',
        bridgeBefore: bridge.before,
        priority: 3.5,
      });
    }
  }

  if (isTracks && Array.isArray(state?.overlap_switches)) {
    for (const sw of state.overlap_switches) {
      if (!sw || !Number.isFinite(Number(sw.at))) continue;
      const toIdx = sw.to ? trackIndex.indexById.get(sw.to) : null;
      const fromIdx = sw.from ? trackIndex.indexById.get(sw.from) : null;
      const boxIndex = toIdx ?? fromIdx ?? 0;
      put(Number(sw.at), {
        boxIndex,
        boxId: boxes[boxIndex]?.id ?? null,
        kind: 'overlap-switch',
        bridgeBefore: null,
        priority: 2.5,
      });
    }
  }

  const visSpans = isTracks ? tracks.visibleSpans(state, trackIndex) : null;
  for (let i = 0; i < boxes.length; i += 1) {
    const p = placements[i];
    if (!p) continue;
    let resumeIdx = i;
    if (visSpans) {
      const covering = visSpans.find((s) => s.id != null && s.start <= p.end && s.end > p.end);
      if (covering) {
        const cIdx = trackIndex.indexById.get(covering.id);
        if (cIdx != null) resumeIdx = cIdx;
      }
    }
    put(p.end, {
      boxIndex: resumeIdx,
      boxId: boxes[resumeIdx]?.id ?? boxes[i]?.id ?? null,
      kind: p.end >= maxFrame ? 'sequence-end' : 'clip-end',
      bridgeBefore: null,
      priority: 1,
    });
  }

  if (!byFrame.has(0)) {
    put(0, {
      boxIndex: 0,
      boxId: boxes[0]?.id ?? null,
      kind: 'sequence-start',
      bridgeBefore: null,
      priority: 1,
    });
  }

  return [...byFrame.values()]
    .sort((a, b) => a.frame - b.frame)
    .map(({ priority: _p, ...stop }) => stop);
}

function pauseActiveMediaForJump(studio) {
  studio?._stopReverseShuttle?.();
  studio?._clearRegionPlayback?.();
  if (studio?.isTimelineExpanded?.()) {
    studio.host?.editor?.expandedTimeline?.stopInlinePlayback?.();
  }
  const active = studio?.activePlayer?.();
  const media = active ? (active.kind === 'sequence' ? active.player : active.video) : null;
  if (media) {
    media.pause?.();
    media.playbackRate = 1;
  }
  if (studio) studio.shuttleSpeed = 0;
}

/**
 * Seeks Studio's active player and Timeline playhead to an exact integer `frame`,
 * including exact `sequenceEnd` without an off-by-one `totalFrames - 1` clamp.
 */
export function seekToTimelineFrame(studio, frame) {
  const editor = studio?.host?.editor;
  if (!editor || !Number.isFinite(frame)) return;
  const maxF = Math.max(0, sequenceTotalFrames(editor.state));
  const targetFrame = clamp(Math.round(frame), 0, maxF);

  pauseActiveMediaForJump(studio);

  if (studio.isTimelineExpanded?.()) {
    editor.setPlayhead?.(targetFrame);
    studio.syncTransport?.();
    return;
  }

  const active = studio.activePlayer?.();
  if (active?.kind === 'video' && ['take', 'chosen'].includes(active.video.dataset?.view)) {
    const shown = active.video;
    const idx = editor.state.boxes.findIndex((b) => b.id === shown.dataset?.box);
    if (idx >= 0) {
      const box = editor.state.boxes[idx];
      const start = tracks.startFrame(editor.state, box.id, (_b, i) => visibleFrames(editor.state, i));
      const vis = visibleFrames(editor.state, idx);
      if (targetFrame === start + vis && vis > 0) {
        const trimmed = shown.dataset?.stacked === '1';
        const offset = trimmed ? 0 : (Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0);
        const endSec = (vis + offset) / FPS;
        const maxDur = Number.isFinite(shown.duration) && shown.duration > 0 ? shown.duration : endSec;
        shown.currentTime = Math.min(maxDur, endSec);
        editor.setPlayhead?.(targetFrame);
        studio.syncTransport?.();
        return;
      }
    }
  }

  if (targetFrame >= maxF && maxF > 0) {
    studio.seekTimeline?.(Math.max(0, targetFrame - 1));
    const after = studio.activePlayer?.();
    if (after?.kind === 'sequence') {
      const dur = after.player.duration;
      if (Number.isFinite(dur) && dur > 0) after.player.seek(dur);
    } else if (after?.kind === 'video' && after.video.dataset?.view === 'full') {
      const dur = Number.isFinite(after.video.duration) && after.video.duration > 0
        ? after.video.duration
        : targetFrame / FPS;
      after.video.currentTime = dur;
    }
    editor.setPlayhead?.(targetFrame);
    studio.syncTransport?.();
    return;
  }

  studio.seekTimeline?.(targetFrame);
  if (editor.playheadFrame !== targetFrame) {
    editor.setPlayhead?.(targetFrame);
  }
  studio.syncTransport?.();
}

export function jumpToCutBoundary(studio, dir) {
  const editor = studio?.host?.editor;
  const boxes = editor?.state?.boxes;
  if (!editor || !Array.isArray(boxes) || !boxes.length) return null;

  const selectedBox = boxes[editor.selected] ?? null;
  const stops = collectCutAndBridgeStops(editor.state, {
    preferredTrack: tracks.enabled(editor.state) ? selectedBox?.track ?? null : null,
  });
  if (!stops.length) return null;

  const current = studio.currentPlayheadFrame?.() ?? editor.playheadFrame ?? 0;
  let target = null;
  if (dir < 0) {
    for (let i = stops.length - 1; i >= 0; i -= 1) {
      if (stops[i].frame < current) {
        target = stops[i];
        break;
      }
    }
    if (!target) target = stops[0];
  } else {
    for (let i = 0; i < stops.length; i += 1) {
      if (stops[i].frame > current) {
        target = stops[i];
        break;
      }
    }
    if (!target) target = stops[stops.length - 1];
  }

  if (Number.isInteger(target.boxIndex) && target.boxIndex >= 0 && target.boxIndex < boxes.length) {
    editor.select?.(target.boxIndex);
  }
  seekToTimelineFrame(studio, target.frame);
  return target;
}

export function jumpToSequenceBoundary(studio, edge) {
  const editor = studio?.host?.editor;
  if (!editor?.state?.boxes?.length) {
    editor?.setPlayhead?.(0);
    studio?.syncTransport?.();
    return 0;
  }
  const targetFrame = edge === 'end' ? sequenceTotalFrames(editor.state) : 0;
  seekToTimelineFrame(studio, targetFrame);
  return targetFrame;
}

function resolveSeamTargetIndex(studio, explicitIndex = null) {
  const editor = studio?.host?.editor;
  const state = editor?.state;
  const boxes = state?.boxes;
  if (!editor || !Array.isArray(boxes) || boxes.length < 2) return null;

  const durationFn = (_b, i) => visibleFrames(state, i);
  const trackIndex = tracks.buildIndex(state, durationFn);
  const hasIncoming = (idx) => {
    if (!Number.isInteger(idx) || idx < 0 || idx >= boxes.length) return false;
    const prev = tracks.enabled(state)
      ? tracks.previousIndex(state, idx, false, trackIndex)
      : (idx > 0 ? idx - 1 : null);
    if (prev == null || prev < 0) return false;
    const seam = trackIndex.startById.get(boxes[idx].id) ?? 0;
    return seam > 0;
  };

  if (Number.isInteger(explicitIndex)) {
    return hasIncoming(explicitIndex) ? explicitIndex : null;
  }

  if (studio?.isTimelineExpanded?.()) {
    const et = editor.expandedTimeline;
    const bridgeBefore = et?.selectedBridgeBefore?.();
    if (bridgeBefore) {
      const bIdx = trackIndex.indexById.get(bridgeBefore);
      if (hasIncoming(bIdx)) return bIdx;
    }
    if (et?.isCalmDeselected?.()) {
      const playhead = studio?.currentPlayheadFrame?.() ?? editor.playheadFrame ?? 0;
      for (let i = 0; i < boxes.length; i += 1) {
        const p = trackIndex.placements[i];
        if (p && playhead >= p.start && playhead < p.end && hasIncoming(i)) return i;
      }
      return null;
    }
  }

  return hasIncoming(editor.selected) ? editor.selected : null;
}

/**
 * Computes the non-destructive `[cut - 1.5s, cut + 1.5s]` incoming seam audition region
 * (clamped cleanly to `[0, availableDuration]`) for the active clip's incoming cut,
 * continuation, or bridge boundary, or `null` when no playable media covers the seam.
 */
export function computeIncomingSeamRegion(studio, explicitIndex = null, { leadSec = DEFAULT_SEAM_LOOP_LEAD_SEC } = {}) {
  const editor = studio?.host?.editor;
  const state = editor?.state;
  if (!editor || !state || editor.pickedLayer?.() || editor.queuing) return null;

  const targetIndex = resolveSeamTargetIndex(studio, explicitIndex);
  if (targetIndex == null) return null;

  const box = state.boxes[targetIndex];
  const durationFn = (_b, i) => visibleFrames(state, i);
  const trackIndex = tracks.buildIndex(state, durationFn);
  const seamFrame = trackIndex.startById.get(box.id) ?? 0;
  if (!(seamFrame > 0)) return null;

  const lead = Number.isFinite(leadSec) && leadSec > 0 ? leadSec : DEFAULT_SEAM_LOOP_LEAD_SEC;
  const exportState = videoExport(editor.status);
  const fullUrl = editor.fullLink && !editor.fullLink.hidden
    ? (editor.fullLink.getAttribute?.('href') || editor.fullLink.href || null)
    : null;
  const hasCurrentMp4 = Boolean(fullUrl && exportState?.ready !== false);

  // Path 1: Instant client-side SequencePlayer playlist (rendered clip takes + optional rendered bridges).
  const playlist = (!hasCurrentMp4 || studio._isSequenceMounted?.()) ? studio.currentSequencePlaylist?.() : null;
  if (playlist && Array.isArray(playlist.segments) && playlist.segments.length > 0 && playlist.totalDuration > 0) {
    const bridgeSeg = playlist.segments.find((s) => s.kind === 'bridge' && s.boxId === box.id) ?? null;
    const boxSeg = playlist.segments.find((s) => s.kind === 'box' && s.boxId === box.id) ?? null;
    if (bridgeSeg || boxSeg) {
      let rawStart;
      let rawEnd;
      let cutSec;
      if (bridgeSeg && !bridgeSeg.movesTimeline) {
        // Inserted bridge: include `lead` seconds of outgoing Clip N-1, the full bridge, and `lead` seconds of Clip N.
        cutSec = bridgeSeg.outputStartSec;
        rawStart = bridgeSeg.outputStartSec - lead;
        rawEnd = bridgeSeg.outputEndSec + lead;
      } else if (bridgeSeg && bridgeSeg.movesTimeline) {
        // Zero-time edit bridge: center ±lead on seamFrame, expanding only if the bridge itself is wider.
        cutSec = videoSeconds(playlist.clock, seamFrame) ?? ((bridgeSeg.outputStartSec + bridgeSeg.outputEndSec) / 2);
        rawStart = Math.min(cutSec - lead, bridgeSeg.outputStartSec - 0.5);
        rawEnd = Math.max(cutSec + lead, bridgeSeg.outputEndSec + 0.5);
      } else {
        cutSec = boxSeg.outputStartSec;
        rawStart = cutSec - lead;
        rawEnd = cutSec + lead;
      }
      const start = clamp(rawStart, 0, playlist.totalDuration);
      const end = clamp(rawEnd, 0, playlist.totalDuration);
      if (end > start + 1e-4) {
        return {
          start: Number(start.toFixed(4)),
          end: Number(end.toFixed(4)),
          cutSec: Number(cutSec.toFixed(4)),
          seamFrame,
          boxIndex: targetIndex,
          boxId: box.id,
        };
      }
    }
  }

  // Path 2: Exported full/partial/preview MP4 or buildable video (or mounted full <video> in tests).
  const shown = exportedVideo(editor.status);
  const activeVid = studio.activeVideo?.();
  const hasFullDomVideo = Boolean(activeVid && activeVid.dataset?.view === 'full');
  const attached = editor.host?.projectAttached === true;
  const canBuild = Boolean(exportState?.can_build && !attached);
  if (!hasCurrentMp4 && !shown?.file && !canBuild && !hasFullDomVideo) return null;

  const clock = shown?.clock?.length
    ? shown.clock
    : (editor.videoClock?.length ? editor.videoClock : videoClock(state, durationFn));

  if (shown?.clock?.length) {
    const covered = shown.clock.reduce((most, [, count, start, moves]) => Math.max(most, moves ? start + count : start), 0);
    if (seamFrame >= covered) return null;
  } else if (canBuild && !shown?.file && !hasFullDomVideo) {
    if (exportState?.mode === 'so_far' && !(targetIndex < exportState.boxes)) return null;
  }

  const cutSec = videoSeconds(clock, seamFrame) ?? (seamFrame / FPS);
  const clockEndFrames = clock?.length
    ? clock.reduce((sum, [vStart, count]) => Math.max(sum, vStart + count), 0)
    : sequenceTotalFrames(state);
  const maxDuration = (hasFullDomVideo && Number.isFinite(activeVid.duration) && activeVid.duration > 0)
    ? activeVid.duration
    : Math.max(clockEndFrames / FPS, sequenceTotalFrames(state) / FPS);

  let rawStart = cutSec - lead;
  let rawEnd = cutSec + lead;
  const seamBridge = (state.bridges ?? []).find((br) => br?.before === box.id && br.bypass !== true && (br.mode ?? 'insert') !== 'replace');
  const bStatus = seamBridge ? editor.bridgeStatusOf?.(box.id) : null;
  const bridgeReady = Boolean(
    seamBridge && bStatus?.status === 'done' && bStatus?.edge_stale !== true
    && (bStatus?.video?.file || bStatus?.video?.filename),
  );
  if (bridgeReady) {
    if (seamBridge.mode === 'edit') {
      const left = Math.max(0, Number(seamBridge.left ?? bStatus?.left) || 0);
      const right = Math.max(0, Number(seamBridge.right ?? bStatus?.right) || 0);
      rawStart = Math.min(rawStart, cutSec - left / FPS - 0.5);
      rawEnd = Math.max(rawEnd, cutSec + right / FPS + 0.5);
    } else {
      const bFrames = Math.max(0, Number(seamBridge.frames ?? bStatus?.video?.frames) || 0);
      if (bFrames > 0) rawStart = Math.min(rawStart, cutSec - bFrames / FPS - lead);
    }
  }

  const start = clamp(rawStart, 0, maxDuration);
  const end = clamp(rawEnd, 0, maxDuration);
  if (!(end > start + 1e-4)) return null;

  return {
    start: Number(start.toFixed(4)),
    end: Number(end.toFixed(4)),
    cutSec: Number(cutSec.toFixed(4)),
    seamFrame,
    boxIndex: targetIndex,
    boxId: box.id,
  };
}

export function canAuditionIncomingSeam(studio) {
  return computeIncomingSeamRegion(studio) !== null;
}

/**
 * Auditions `[cut - 1.5s, cut + 1.5s]` in a continuous seamless loop across the active clip's
 * incoming cut / continuation / bridge boundary WITHOUT mutating `editor.rangeIn` or `editor.rangeOut`.
 */
export function auditionIncomingSeam(studio, { leadSec = DEFAULT_SEAM_LOOP_LEAD_SEC } = {}) {
  const region = computeIncomingSeamRegion(studio, null, { leadSec });
  if (!region) return null;
  studio.playRegion({
    start: region.start,
    end: region.end,
    view: 'full',
    loop: true,
  });
  return region;
}

function isCommandPaletteShortcut(event, { editable = false } = {}) {
  if (!event) return false;
  const key = String(event.key ?? '');
  const code = String(event.code ?? '');
  // Ctrl+/ or Cmd+/
  if ((event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey) {
    if (key === '/' || code === 'Slash') return !editable;
  }
  return false;
}

function isPaletteToggleShortcut(event, { editable = false } = {}) {
  if (isCommandPaletteShortcut(event, { editable })) return true;
  if (!event) return false;
  const key = String(event.key ?? '');
  const code = String(event.code ?? '');
  // Plain `?` (Shift + `/` on US layouts, or direct `?` key on international layouts)
  if (!editable && !event.ctrlKey && !event.metaKey && !event.altKey) {
    if (key === '?' || (event.shiftKey && (key === '/' || code === 'Slash'))) return true;
  }
  return false;
}

/**
 * Handles NLE shuttle, cut-jump, sequence home/end, incoming seam audition (`P`),
 * and `Ctrl+/` / `Cmd+/` command-palette shortcuts when focus is outside editable fields and other modals.
 * All single-character shortcuts strictly obey WCAG 2.2 SC 2.1.4 `shortcutMode` ('single' | 'modifier' | 'off').
 */
export function handleExtraStudioKey(studio, event, { editable = false, inModal = false } = {}) {
  if (!studio || !event || editable || inModal || event.defaultPrevented || event.isComposing) return false;

  const prefs = typeof studio.getShortcutPrefs === 'function'
    ? studio.getShortcutPrefs()
    : resolvePrefsInput(studio.shortcutPrefs ?? loadShortcutPrefs());

  // `Ctrl+/` / `Cmd+/` (or remapped commandPalette) opens the unified Keyboard Shortcuts & Command Palette from any Studio screen.
  if (!event.repeat && matchesActionShortcut(event, 'commandPalette', prefs, 'studio')) {
    event.preventDefault();
    event.stopPropagation();
    studio.openShortcuts?.();
    return true;
  }

  // Timeline transport & seam hotkeys apply only on Viewer / Timeline views (not Focus pages like Story or Cast).
  if (studio.focusPage) return false;

  if (matchesActionShortcut(event, 'jumpSequenceStart', prefs, 'studio')) {
    event.preventDefault();
    event.stopPropagation();
    jumpToSequenceBoundary(studio, 'start');
    return true;
  }
  if (matchesActionShortcut(event, 'jumpSequenceEnd', prefs, 'studio')) {
    event.preventDefault();
    event.stopPropagation();
    jumpToSequenceBoundary(studio, 'end');
    return true;
  }
  if (matchesActionShortcut(event, 'stepPrevGrid', prefs, 'studio')) {
    event.preventDefault();
    event.stopPropagation();
    studio.stepFrames(-17);
    return true;
  }
  if (matchesActionShortcut(event, 'stepNextGrid', prefs, 'studio')) {
    event.preventDefault();
    event.stopPropagation();
    studio.stepFrames(17);
    return true;
  }
  if (matchesActionShortcut(event, 'stepPrevFrame', prefs, 'studio')) {
    event.preventDefault();
    event.stopPropagation();
    studio.stepFrames(-1);
    return true;
  }
  if (matchesActionShortcut(event, 'stepNextFrame', prefs, 'studio')) {
    event.preventDefault();
    event.stopPropagation();
    studio.stepFrames(1);
    return true;
  }
  if (matchesActionShortcut(event, 'prevCut', prefs, 'studio')) {
    event.preventDefault();
    event.stopPropagation();
    jumpToCutBoundary(studio, -1);
    return true;
  }
  if (matchesActionShortcut(event, 'nextCut', prefs, 'studio')) {
    event.preventDefault();
    event.stopPropagation();
    jumpToCutBoundary(studio, 1);
    return true;
  }
  if (matchesActionShortcut(event, 'auditionSeam', prefs, 'studio')) {
    event.preventDefault();
    event.stopPropagation();
    auditionIncomingSeam(studio);
    return true;
  }

  return false;
}

// ============================================================================
// Command Registry & Fuzzy / Substring Matcher
// ============================================================================

function ensureViewerActive(studio) {
  if (studio?.focusPage) studio.backToViewer?.();
}

function runDeleteSelected(studio, { lift = false } = {}) {
  ensureViewerActive(studio);
  const editor = studio?.host?.editor;
  if (!editor || editor.readOnly?.length) return;
  if (studio.isTimelineExpanded?.()) {
    const et = editor.expandedTimeline;
    if (et?.isCalmDeselected?.()) return;
    editor.deleteSelected?.({ lift });
    return;
  }
  if (!lift && studio.inspectorTarget?.kind === 'patch' && studio.inspectorTarget.boxId && studio.inspectorTarget.patchId) {
    editor.removePatch?.(studio.inspectorTarget.boxId, studio.inspectorTarget.patchId);
  } else {
    editor.deleteSelected?.({ lift });
  }
}

export function buildStudioCommands(studio) {
  const prefs = typeof studio?.getShortcutPrefs === 'function'
    ? studio.getShortcutPrefs()
    : resolvePrefsInput(studio?.shortcutPrefs ?? 'single');
  const hasBoxes = () => Boolean(studio?.host?.editor?.state?.boxes?.length);
  const isWritable = () => Boolean(hasBoxes() && !studio?.host?.editor?.readOnly?.length);
  const hasRange = () => {
    const editor = studio?.host?.editor;
    return Boolean(editor?.activeRange?.() || Number.isFinite(editor?.rangeIn) || Number.isFinite(editor?.rangeOut));
  };
  const selectedColorTarget = () => {
    const editor = studio?.host?.editor;
    const ci = editor?.colorInspector;
    if (!editor || !ci) return null;
    const sel = typeof ci._selectedClip === 'function'
      ? ci._selectedClip()
      : (editor.state?.boxes?.length
        ? {
          clip: editor.state.boxes[Number.isInteger(editor.selected) ? editor.selected : 0],
          index: Number.isInteger(editor.selected) ? editor.selected : 0,
        }
        : null);
    if (!sel?.clip) return null;
    return { editor, ci, sel };
  };
  const colorMutationAvailability = ({ requireCopied = false } = {}) => {
    const target = selectedColorTarget();
    if (!target) return { enabled: false, reason: 'Select a clip to adjust Color Grading.' };
    const { editor, ci, sel } = target;
    if (editor.readOnly?.length || ci._locked) {
      return { enabled: false, reason: 'Read-only timeline: Color Grading edits are disabled.' };
    }
    if (tracks.isBoxOnLockedTrack(editor.state, sel.clip)) {
      return { enabled: false, reason: 'Unlock the selected track to edit Color Grading.' };
    }
    if (requireCopied && !ci._copiedGrade) {
      return { enabled: false, reason: 'Copy a Color Grade from a clip first.' };
    }
    return { enabled: true, reason: '' };
  };
  const trimModeAvailability = () => {
    const editor = studio?.host?.editor;
    const et = editor?.expandedTimeline;
    if (editor?.readOnly?.length) {
      return { enabled: false, reason: 'Read-only timeline: Trim Mode is disabled.' };
    }
    if (!et?.active || typeof et.toggleTrimMode !== 'function') {
      return { enabled: false, reason: 'Open Expanded Timeline to use Trim Mode.' };
    }
    return { enabled: true, reason: '' };
  };
  const isChecklistOpen = () => {
    if (studio?._checklistState && typeof studio._checklistState.dismissed === 'boolean') {
      return !studio._checklistState.dismissed;
    }
    if (studio?.onboardingChecklistEl) {
      return !studio.onboardingChecklistEl.hidden;
    }
    return false;
  };
  const checkAssistant = (id) => {
    if (typeof studio?.assistantAvailability === 'function') return studio.assistantAvailability(id);
    const editor = studio?.host?.editor;
    if (id === 'checkpoint-diff') {
      return studio?.host ? { enabled: true, reason: '' } : { enabled: false, reason: 'Open a project to compare checkpoints.' };
    }
    if (!editor) return { enabled: false, reason: 'Open a timeline to use this assistant.' };
    if (id === 'rough-cut') {
      const reason = editor.roughCutAdvisorDisabledReason?.() ?? (!hasBoxes() ? 'Add at least one clip to analyze rough-cut pacing.' : '');
      return { enabled: !reason, reason };
    }
    if (id === 'cutaway') {
      const reason = editor.cutawayAssistantDisabledReason?.()
        ?? (!hasBoxes() ? 'Add at least one clip to insert a cutaway layer.'
          : editor.readOnly?.length ? 'Read-only timeline: cutaway layers cannot be added.' : '');
      return { enabled: !reason, reason };
    }
    if (id === 'continuity-sheet') {
      const reason = editor.continuitySheetDisabledReason?.() ?? (!hasBoxes() ? 'Add at least one clip to open the continuity sheet.' : '');
      return { enabled: !reason, reason };
    }
    if (id === 'join-repair') {
      const reason = editor.joinRepairDisabledReason?.()
        ?? ((editor.state?.boxes?.length ?? 0) < 2 ? 'Requires at least two clips with an incoming join.'
          : editor.readOnly?.length ? 'Read-only timeline: join repairs are disabled.' : '');
      return { enabled: !reason, reason };
    }
    if (id === 'seam-inspector') {
      const reason = editor.seamInspectorDisabledReason?.()
        ?? ((editor.state?.boxes?.length ?? 0) < 2 && !(editor.state?.overlaps?.length > 0)
          ? 'Requires at least two clips to inspect a seam.' : '');
      return { enabled: !reason, reason };
    }
    if (id === 'transcript-panel') {
      const reason = editor.transcriptPanelDisabledReason?.()
        ?? (!editor.audioLanes?.text ? 'Import timed text (SRT, WebVTT, or Whisper JSON) to use the Transcript Panel.' : '');
      return { enabled: !reason, reason };
    }
    if (id === 'beat-edit') {
      const clips = editor.audioLanes?.clips?.length ? editor.audioLanes.clips : (editor.state?.audio_clips ?? []);
      const reason = editor.beatEditDisabledReason?.()
        ?? (!clips.length ? 'Add an audio track to use Beat-Edit Controls.' : '');
      return { enabled: !reason, reason };
    }
    return { enabled: false, reason: '' };
  };

  // Unified Studio action catalog keyed by DEFAULT_KEYMAP action IDs.
  // Every studio-scoped DEFAULT_KEYMAP entry is derived from this catalog so the shortcut
  // registry and Command Palette share a single source of truth.
  const keymapSpecs = {
    // 1. Playback & Shuttle
    togglePlayback: {
      id: 'toggle-playback',
      description: 'Start or pause active sequence or clip playback',
      keywords: 'play pause start stop transport video audio',
      isEnabled: () => hasBoxes(),
      run: (s) => { ensureViewerActive(s); s.togglePlayback?.(); },
    },
    shuttleBack: {
      id: 'shuttle-reverse',
      description: 'Step or shuttle backward; press twice for 2× reverse speed',
      keywords: 'rewind reverse backward jkl shuttle speed',
      isEnabled: () => hasBoxes(),
      run: (s) => { ensureViewerActive(s); s.shuttle?.(-1); },
    },
    shuttleStop: {
      id: 'shuttle-stop',
      description: 'Pause playback and reset shuttle speed to 1×',
      keywords: 'pause stop halt jkl shuttle reset',
      isEnabled: () => hasBoxes(),
      run: (s) => { ensureViewerActive(s); s.shuttle?.(0); },
    },
    shuttleForward: {
      id: 'shuttle-forward',
      description: 'Play forward at 1×; press again for 2× speed',
      keywords: 'fast forward speed jkl shuttle 2x',
      isEnabled: () => hasBoxes(),
      run: (s) => { ensureViewerActive(s); s.shuttle?.(1); },
    },
    stepPrevFrame: {
      id: 'step-prev-frame',
      description: 'Nudge playhead backward by 1 frame (1/24s)',
      keywords: 'previous frame step back nudge comma arrow left',
      isEnabled: () => hasBoxes(),
      run: (s) => { ensureViewerActive(s); s.stepFrames?.(-1); },
    },
    stepNextFrame: {
      id: 'step-next-frame',
      description: 'Nudge playhead forward by 1 frame (1/24s)',
      keywords: 'next frame step forward nudge period arrow right',
      isEnabled: () => hasBoxes(),
      run: (s) => { ensureViewerActive(s); s.stepFrames?.(1); },
    },
    stepPrevGrid: {
      id: 'step-prev-grid',
      description: 'Jump playhead back by one 5-token H3 latent stride (−17f)',
      keywords: '17 frames latent grid step back stride shift comma',
      isEnabled: () => hasBoxes(),
      run: (s) => { ensureViewerActive(s); s.stepFrames?.(-17); },
    },
    stepNextGrid: {
      id: 'step-next-grid',
      description: 'Jump playhead forward by one 5-token H3 latent stride (+17f)',
      keywords: '17 frames latent grid step forward stride shift period',
      isEnabled: () => hasBoxes(),
      run: (s) => { ensureViewerActive(s); s.stepFrames?.(17); },
    },
    jumpTimecode: {
      id: 'jump-timecode',
      description: 'Focus the playhead timecode input to seek to a timecode or frame number',
      keywords: 'timecode frame jump seek go to',
      isEnabled: () => Boolean(studio?.transport),
      run: (s) => { ensureViewerActive(s); s.transport?.openTimecodeInput?.(); },
    },
    jumpSequenceStart: {
      id: 'jump-sequence-start',
      description: 'Move playhead to frame 0 at the start of the timeline',
      keywords: 'home start beginning first frame zero head',
      isEnabled: () => true,
      run: (s) => { ensureViewerActive(s); jumpToSequenceBoundary(s, 'start'); },
    },
    jumpSequenceEnd: {
      id: 'jump-sequence-end',
      description: 'Move playhead to the final frame of the timeline',
      keywords: 'end finish tail last frame duration',
      isEnabled: () => hasBoxes(),
      run: (s) => { ensureViewerActive(s); jumpToSequenceBoundary(s, 'end'); },
    },
    toggleAudioScrub: {
      id: 'toggle-audio-scrub',
      label: () => (studio?.getAudioScrubbing?.() ? 'Toggle audio scrubbing (On)' : 'Toggle audio scrubbing'),
      description: 'Audition short audio grains while dragging the paused playhead or stepping frames',
      keywords: 'audio scrub scrubbing audition sound grain playhead drag step mute',
      isEnabled: () => true,
      run: (s) => { ensureViewerActive(s); s.toggleAudioScrubbing?.(undefined, { announce: true }); },
    },

    // 2. Seam & Continuity
    auditionSeam: {
      id: 'audition-incoming-seam',
      description: 'Loop across the active clip’s incoming cut or bridge without changing In/Out marks',
      keywords: 'audition seam loop incoming cut join bridge transition continuity preview',
      isEnabled: () => canAuditionIncomingSeam(studio),
      run: (s) => { ensureViewerActive(s); auditionIncomingSeam(s); },
    },
    prevCut: {
      id: 'jump-prev-cut',
      description: 'Move playhead and clip selection to the preceding edit or bridge edge',
      keywords: 'previous cut clip seam bridge boundary edit point bracket left',
      isEnabled: () => hasBoxes(),
      run: (s) => { ensureViewerActive(s); jumpToCutBoundary(s, -1); },
    },
    nextCut: {
      id: 'jump-next-cut',
      description: 'Move playhead and clip selection to the next edit or bridge edge',
      keywords: 'next cut clip seam bridge boundary edit point bracket right',
      isEnabled: () => hasBoxes(),
      run: (s) => { ensureViewerActive(s); jumpToCutBoundary(s, 1); },
    },
    matchFrame: {
      id: 'match-frame',
      description: 'Switch viewer to the underlying Clip, Bridge, or Patch at its exact local source frame',
      keywords: 'match frame source clip bridge patch reveal jump',
      isEnabled: () => hasBoxes(),
      run: (s) => { ensureViewerActive(s); s.runMatchFrame?.(); },
    },
    frameCapture: {
      id: 'frame-capture',
      description: 'Capture current frame to PNG, Slots, Cast look, or clip guide',
      keywords: 'capture frame grab slots png cast guide still',
      isEnabled: () => Boolean(studio?.transport?.frameCaptureButton && !studio.transport.frameCaptureButton.disabled),
      run: (s) => {
        ensureViewerActive(s);
        s.transport?.frameCapture?.open?.(s.transport?.frameCaptureButton);
      },
    },
    grabFrame: {
      id: 'grab-frame-png',
      description: 'Download the current playhead frame as a PNG image',
      keywords: 'grab frame png screenshot still download',
      isEnabled: () => Boolean(studio?._canGrabFrame?.()),
      run: (s) => { ensureViewerActive(s); s.grabCurrentFrame?.({ mode: 'download' }); },
    },

    // 3. Editing & Patches
    markIn: {
      id: 'mark-in',
      description: 'Set the non-destructive range In point at the current playhead frame',
      keywords: 'mark in range start bracket patch chunk',
      isEnabled: () => hasBoxes(),
      run: (s) => {
        ensureViewerActive(s);
        s.host?.editor?.setRangeIn?.(s.currentPlayheadFrame?.() ?? 0);
        s.syncRangeLoopPlayback?.();
        s.syncVideoLoop?.();
        s.syncTransport?.();
      },
    },
    markOut: {
      id: 'mark-out',
      description: 'Set the non-destructive range Out point at the current playhead frame',
      keywords: 'mark out range end bracket patch chunk',
      isEnabled: () => hasBoxes(),
      run: (s) => {
        ensureViewerActive(s);
        s.host?.editor?.setRangeOut?.(s.currentPlayheadFrame?.() ?? 0);
        s.syncRangeLoopPlayback?.();
        s.syncVideoLoop?.();
        s.syncTransport?.();
      },
    },
    clearRange: {
      id: 'clear-range',
      description: 'Remove active In and Out range markers',
      keywords: 'clear reset unmark in out range selection',
      isEnabled: () => hasRange(),
      run: (s) => {
        ensureViewerActive(s);
        s.host?.editor?.clearRange?.();
        s.syncRangeLoopPlayback?.();
        s.syncVideoLoop?.();
        s.syncTransport?.();
      },
    },
    split: {
      id: 'split-clip',
      description: 'Razor-split the clip under the playhead into two non-destructive trims',
      keywords: 'split razor blade cut divide clip playhead',
      isEnabled: () => isWritable(),
      run: (s) => { ensureViewerActive(s); s.splitAtPlayhead?.(); },
    },
    toggleTrimMode: {
      id: 'toggle-trim-mode',
      label: () => {
        const et = studio?.host?.editor?.expandedTimeline;
        const active = Boolean(et?.active && (typeof et.isTrimMode === 'function' ? et.isTrimMode() : et._trimMode));
        return active ? 'Disable Trim Mode (Slip, Roll, Slide) (Active)' : 'Enable Trim Mode (Slip, Roll, Slide)';
      },
      description: 'Toggle Slip, Roll, and Slide trim handles in the Expanded Timeline',
      keywords: 'trim mode slip roll slide edit handles expanded timeline',
      isEnabled: () => trimModeAvailability().enabled,
      disabledReason: () => trimModeAvailability().reason,
      run: (s) => {
        ensureViewerActive(s);
        const editor = s.host?.editor;
        const et = editor?.expandedTimeline;
        if (et?.active && !editor?.readOnly?.length) et.toggleTrimMode?.();
      },
    },
    toggleDisable: {
      id: 'toggle-disable',
      description: 'Toggle non-destructive disabled state on the selected timeline item',
      keywords: 'disable enable mute bypass clip audio bridge patch toggle',
      isEnabled: () => isWritable(),
      run: (s) => { ensureViewerActive(s); s.toggleSelectedDisabled?.(); },
    },
    toggleTrackLock: {
      id: 'toggle-track-lock',
      description: 'Lock or unlock the currently selected video or audio track',
      keywords: 'track lock unlock protect freeze lane',
      isEnabled: () => Boolean(isWritable() && typeof studio?.toggleSelectedTrackLock === 'function'),
      run: (s) => { ensureViewerActive(s); s.toggleSelectedTrackLock?.(); },
    },
    marker: {
      id: 'add-marker',
      description: 'Place or edit a timeline ruler marker at the current frame',
      keywords: 'marker flag cue note ruler beat',
      isEnabled: () => isWritable(),
      run: (s) => { ensureViewerActive(s); s.addOrEditMarkerAtPlayhead?.(); },
    },
    prevMarker: {
      id: 'prev-marker',
      description: 'Move playhead to the previous ruler marker',
      keywords: 'previous marker jump back ruler flag',
      isEnabled: () => hasBoxes(),
      run: (s) => { ensureViewerActive(s); s.jumpToMarker?.(-1); },
    },
    nextMarker: {
      id: 'next-marker',
      description: 'Move playhead to the next ruler marker',
      keywords: 'next marker jump forward ruler flag',
      isEnabled: () => hasBoxes(),
      run: (s) => { ensureViewerActive(s); s.jumpToMarker?.(1); },
    },
    copyAttributes: {
      id: 'copy-attributes',
      description: 'Copy clip settings, memory, and LoRAs to clipboard',
      keywords: 'copy attributes clip settings paste',
      isEnabled: () => hasBoxes(),
      run: (s) => { ensureViewerActive(s); s.host?.editor?.copyAttributes?.(); },
    },
    pasteAttributes: {
      id: 'paste-attributes',
      description: 'Apply copied clip attributes selectively to target clips',
      keywords: 'paste attributes clip settings apply',
      isEnabled: () => isWritable(),
      run: (s) => { ensureViewerActive(s); s.host?.editor?.pasteAttributes?.(); },
    },
    openColorGrading: {
      id: 'open-color-grading',
      label: () => (
        studio?.inspectorVisible && studio?.host?.editor?.activeTab === 'color'
          ? 'Color Grading (Open)'
          : 'Open Color Grading'
      ),
      description: 'Open the Inspector Color Grading tab for primary balance, exposure, and LUTs',
      keywords: 'color grading grade lut exposure contrast saturation temperature tint lift gamma gain inspector',
      isEnabled: () => Boolean(studio?.host?.editor),
      run: (s) => { s.openColorGrading?.(); },
    },
    toggleColorBypass: {
      id: 'toggle-color-bypass',
      label: () => {
        const target = selectedColorTarget();
        if (!target) return 'Toggle Color Grade Bypass';
        const grade = clipColorGrade(target.editor.state, target.sel.index);
        return grade.enabled === false
          ? 'Restore Color Grade (Bypassed)'
          : 'Bypass Color Grade (Grade On)';
      },
      description: 'Bypass or re-enable the active clip’s Color Grade without losing settings',
      keywords: 'color grade grading bypass toggle before after compare disable enable',
      isEnabled: () => colorMutationAvailability().enabled,
      disabledReason: () => colorMutationAvailability().reason,
      run: (s) => { ensureViewerActive(s); s.toggleColorBypass?.(); },
    },
    copyColorGrade: {
      id: 'copy-color-grade',
      description: 'Copy the selected clip’s Color Grade settings to the color clipboard',
      keywords: 'color grade grading copy clipboard lut balance',
      isEnabled: () => Boolean(selectedColorTarget()),
      disabledReason: () => (selectedColorTarget() ? '' : 'Select a clip to copy its Color Grade.'),
      run: (s) => { ensureViewerActive(s); s.copyColorGrade?.(); },
    },
    pasteColorGrade: {
      id: 'paste-color-grade',
      description: 'Paste the copied Color Grade onto the currently selected clip',
      keywords: 'color grade grading paste apply clipboard lut balance',
      isEnabled: () => colorMutationAvailability({ requireCopied: true }).enabled,
      disabledReason: () => colorMutationAvailability({ requireCopied: true }).reason,
      run: (s) => { ensureViewerActive(s); s.pasteColorGrade?.(); },
    },
    resetColorGrade: {
      id: 'reset-color-grade',
      description: 'Reset the selected clip’s Color Grade back to neutral defaults',
      keywords: 'color grade grading reset clear neutral default',
      isEnabled: () => colorMutationAvailability().enabled,
      disabledReason: () => colorMutationAvailability().reason,
      run: (s) => { ensureViewerActive(s); s.resetColorGrade?.(); },
    },
    deleteSelected: {
      id: 'delete-selected',
      description: 'Delete the selected patch, bridge, or clip and close the gap',
      keywords: 'delete remove ripple clip patch bridge',
      isEnabled: () => isWritable(),
      run: (s) => runDeleteSelected(s, { lift: false }),
    },
    liftDeleteSelected: {
      id: 'lift-delete-selected',
      description: 'Remove the selected clip without shifting downstream track timing',
      keywords: 'lift delete gap track remove',
      isEnabled: () => isWritable(),
      run: (s) => runDeleteSelected(s, { lift: true }),
    },
    undo: {
      id: 'undo',
      description: 'Revert the most recent timeline change',
      keywords: 'undo revert history back',
      isEnabled: () => Boolean(studio?.host?.history?.canUndo),
      run: (s) => s.host?.undo?.(),
    },
    redo: {
      id: 'redo',
      description: 'Re-apply the most recently undone timeline change',
      keywords: 'redo restore history forward',
      isEnabled: () => Boolean(studio?.host?.history?.canRedo),
      run: (s) => s.host?.redo?.(),
    },

    // 4. Project & View
    toggleVideoScopes: {
      id: 'toggle-video-scopes',
      label: () => (studio?.sequencePlayer?.scopesOpen ? 'Hide Video Scopes (Open)' : 'Show Video Scopes'),
      description: 'Toggle live waveform, RGB parade, histogram, and vectorscope drawer',
      keywords: 'video scopes waveform parade histogram vectorscope luma chroma color monitor drawer',
      isEnabled: () => Boolean(studio?.sequencePlayer && typeof studio.sequencePlayer.toggleScopes === 'function'),
      disabledReason: () => (
        studio?.sequencePlayer && typeof studio.sequencePlayer.toggleScopes === 'function'
          ? ''
          : 'Open Full sequence playback to view live Video Scopes.'
      ),
      run: (s) => { ensureViewerActive(s); s.toggleVideoScopes?.(); },
    },
    toggleMediaPool: {
      id: 'toggle-media-pool',
      label: () => (studio?.mediaPoolVisible ? 'Hide Media Pool (Open)' : 'Show Media Pool'),
      description: 'Show or hide the Media Pool asset drawer',
      keywords: 'media pool drawer bin clips audio pictures assets library',
      isEnabled: () => Boolean(studio && typeof studio.setMediaPoolVisible === 'function'),
      run: (s) => { s.setMediaPoolVisible?.(!s.mediaPoolVisible, { user: true }); },
    },
    toggleGenerationHistory: {
      id: 'toggle-generation-history',
      label: () => (studio?.genHistoryDrawer?.isOpen ? 'Hide Generation History (Open)' : 'Show Generation History'),
      description: 'Browse and reuse past prompts, seeds, and renders across projects',
      keywords: 'generation history drawer renders prompts seeds takes past',
      isEnabled: () => Boolean(studio?.genHistoryDrawer && typeof studio.toggleGenerationHistory === 'function'),
      run: (s) => { s.toggleGenerationHistory?.(); },
    },
    toggleChecklist: {
      id: 'toggle-checklist',
      label: () => (isChecklistOpen() ? 'Hide First-Sequence Checklist (Open)' : 'Show First-Sequence Checklist'),
      description: 'Show or hide the guided First-Sequence onboarding checklist',
      keywords: 'first sequence checklist onboarding guide tutorial steps getting started',
      isEnabled: () => Boolean(studio && typeof studio.toggleOnboardingChecklistVisibility === 'function'),
      run: (s) => { s.toggleOnboardingChecklistVisibility?.(); },
    },
    openProjectLibrary: {
      id: 'open-project-library',
      description: 'Switch, organize, or create Studio projects',
      keywords: 'library projects switch open folder',
      isEnabled: () => Boolean(studio?.host && !studio.host.project && studio.host.editor?.host?.projectAttached !== true),
      run: (s) => s.openLibrary?.(),
    },
    searchTimeline: {
      id: 'search-timeline',
      description: 'Open and focus the Edit Index search box',
      keywords: 'search find edit index clips markers filter',
      isEnabled: () => Boolean(studio?.host?.editor?.timelineIndex),
      run: (s) => {
        ensureViewerActive(s);
        if (s.layout?.minimized) s.setTimelineMinimized?.(false);
        s.host?.editor?.timelineIndex?.focusSearch?.({ openDrawer: true });
      },
    },
    help: {
      id: 'toggle-shortcuts',
      description: 'Search commands, configure shortcut mode, or download diagnostics',
      keywords: 'shortcuts help commands palette hotkeys ? ctrl/',
      isEnabled: () => Boolean(studio),
      run: (s) => s.toggleShortcutsDialog?.(),
    },
    commandPalette: {
      id: 'open-command-palette',
      description: 'Open the searchable command palette and keyboard shortcuts reference',
      keywords: 'command palette shortcuts search commands ctrl/',
      isEnabled: () => Boolean(studio),
      run: (s) => s.openShortcuts?.(),
    },
    closeStudio: {
      id: 'close-studio',
      description: 'Clear multi-selection, dismiss active overlay, or return to the ComfyUI workflow graph',
      keywords: 'close exit leave studio back graph clear multi-selection deselect dismiss',
      isEnabled: () => Boolean(studio && !studio.root?.hidden),
      run: (s) => {
        if ((s?.host?.editor?.selectedIds?.size ?? 0) > 1) s.host.editor.clearSelection?.();
        else s.close?.();
      },
    },
  };

  const keymapCommands = Object.values(DEFAULT_KEYMAP)
    .filter((entry) => entry.scope === 'studio')
    .map((entry) => {
      const spec = Object.prototype.hasOwnProperty.call(keymapSpecs, entry.id) ? keymapSpecs[entry.id] : null;
      const label = spec && typeof spec.label === 'function'
        ? spec.label()
        : (spec?.label ?? entry.label);
      const { combos } = formatActionCombos(entry.id, prefs);
      const cmd = {
        id: spec?.id ?? entry.id,
        category: entry.category,
        label,
        description: spec?.description ?? '',
        shortcuts: combos,
        action: entry.id,
        keywords: spec?.keywords ?? `${entry.label.toLowerCase()} ${entry.category.toLowerCase()}`,
        isEnabled: spec?.isEnabled ?? (() => false),
        run: spec?.run ?? null,
      };
      if (spec?.disabledReason) cmd.disabledReason = spec.disabledReason;
      return cmd;
    });

  // Palette-only commands without default keybindings in DEFAULT_KEYMAP.
  const paletteOnlyCommands = [
    // 1. Playback & Shuttle
    {
      id: 'toggle-loop',
      category: 'Playback & Shuttle',
      label: 'Toggle loop playback',
      description: 'Loop the marked In/Out range or the active sequence/take',
      shortcuts: [],
      keywords: 'loop repeat cycle range playback',
      isEnabled: () => hasBoxes(),
      run: (s) => { ensureViewerActive(s); s.toggleLoop?.(); },
    },

    // 2. Seam & Continuity
    {
      id: 'play-incoming-join',
      category: 'Seam & Continuity',
      label: 'Play incoming join once',
      description: 'Play across the selected clip’s incoming join once without looping',
      shortcuts: [],
      keywords: 'play join once preview cut seam transition',
      isEnabled: () => Boolean(studio?.host?.editor?.joinPreviewRegion?.() || canAuditionIncomingSeam(studio)),
      run: (s) => {
        ensureViewerActive(s);
        const region = s.host?.editor?.joinPreviewRegion?.() ?? computeIncomingSeamRegion(s);
        if (region) s.playRegion?.({ start: region.start, end: region.end, view: 'full', loop: false });
      },
    },
    {
      id: 'branch-at-playhead',
      category: 'Seam & Continuity',
      label: 'Branch continuation clip at playhead',
      description: 'Split and branch a new AI continuation clip from the current playhead frame',
      shortcuts: [],
      keywords: 'branch fork continuation clip playhead',
      isEnabled: () => isWritable(),
      run: (s) => { ensureViewerActive(s); s.branchAtPlayhead?.(); },
    },
    {
      id: 'open-continuity-sheet',
      category: 'Seam & Continuity',
      label: 'Open Continuity Sheet',
      description: 'View contact sheet, identity checks, and exportable storyboard report',
      shortcuts: [],
      keywords: 'continuity sheet contact storyboard report audit export assistant',
      isEnabled: () => checkAssistant('continuity-sheet').enabled,
      disabledReason: () => checkAssistant('continuity-sheet').reason,
      run: (s) => { s.openContinuitySheet?.(); },
    },
    {
      id: 'open-join-repair',
      category: 'Seam & Continuity',
      label: 'Open AI Continuity Doctor (Join Repair)',
      description: 'Diagnose and repair disconnected clip joins with non-destructive recipes',
      shortcuts: [],
      keywords: 'ai continuity doctor join repair fix seam bridge diagnose assistant',
      isEnabled: () => checkAssistant('join-repair').enabled,
      disabledReason: () => checkAssistant('join-repair').reason,
      run: (s) => { s.openJoinRepair?.(); },
    },
    {
      id: 'open-seam-inspector',
      category: 'Seam & Continuity',
      label: 'Open Seam A/B Frame Inspector',
      description: 'Compare outgoing and incoming seam frames with split wipe, onion skin, and diff',
      shortcuts: [],
      keywords: 'seam inspector a/b frame compare wipe onion diff outgoing incoming cut assistant',
      isEnabled: () => checkAssistant('seam-inspector').enabled,
      disabledReason: () => checkAssistant('seam-inspector').reason,
      run: (s) => { s.openSeamInspector?.(); },
    },

    // 3. Editing & Patches
    {
      id: 'extend-clip-head',
      category: 'Editing & Patches',
      label: 'Extend Clip Head...',
      description: 'Generate new frames before the start of the selected clip',
      shortcuts: [],
      keywords: 'extend clip head pre-extend generative frames before start',
      isEnabled: () => {
        if (!isWritable()) return false;
        const ed = studio?.host?.editor;
        const idx = ed?.selected ?? -1;
        if (idx < 0 || !ed?.state?.boxes?.[idx]) return false;
        if (tracks.isBoxOnLockedTrack(ed.state, ed.state.boxes[idx])) return false;
        if (!ed.isClipRendered?.(idx)) return false;
        const ctxFrames = ed.host?.context?.() ?? 39;
        return Boolean(canGenerativeExtend(ed.state, idx, 'head', { contextFrames: ctxFrames }).allowed);
      },
      run: (s) => {
        const ed = s?.host?.editor;
        if (!ed || ed.selected < 0) return;
        ed.openExtendDialog?.(ed.selected, { direction: 'head' });
      },
    },
    {
      id: 'extend-clip-tail',
      category: 'Editing & Patches',
      label: 'Extend Clip Tail...',
      description: 'Generate new frames after the end of the selected clip',
      shortcuts: [],
      keywords: 'extend clip tail generative frames after end continue',
      isEnabled: () => {
        if (!isWritable()) return false;
        const ed = studio?.host?.editor;
        const idx = ed?.selected ?? -1;
        if (idx < 0 || !ed?.state?.boxes?.[idx]) return false;
        if (tracks.isBoxOnLockedTrack(ed.state, ed.state.boxes[idx])) return false;
        if (!ed.isClipRendered?.(idx)) return false;
        const ctxFrames = ed.host?.context?.() ?? 39;
        return Boolean(canGenerativeExtend(ed.state, idx, 'tail', { contextFrames: ctxFrames }).allowed);
      },
      run: (s) => {
        const ed = s?.host?.editor;
        if (!ed || ed.selected < 0) return;
        ed.openExtendDialog?.(ed.selected, { direction: 'tail' });
      },
    },
    {
      id: 'edit-range-ai',
      category: 'Editing & Patches',
      label: 'Edit marked range with AI (Chunk / Bridge)',
      description: 'Create a surgical AI chunk patch on a clip or open a Bridge across a cut',
      shortcuts: [],
      keywords: 'edit range ai chunk patch repaint bridge',
      isEnabled: () => Boolean(isWritable() && studio?.host?.editor?.activeRange?.()),
      run: (s) => {
        ensureViewerActive(s);
        const range = s.host?.editor?.activeRange?.();
        s.editChunkFromRange?.({
          inFrame: range?.inFrame ?? null,
          outFrame: range?.outFrame ?? null,
          frame: s.currentPlayheadFrame?.() ?? 0,
        });
      },
    },
    {
      id: 'create-audio-patch',
      category: 'Editing & Patches',
      label: 'Create audio edit on marked range',
      description: 'Mute, duck, or regenerate audio over the marked In/Out clip range',
      shortcuts: [],
      keywords: 'audio patch mute duck sound voice range',
      isEnabled: () => Boolean(studio?._canQuickCreateRangePatch?.({ readOnly: !isWritable() })),
      run: (s) => {
        ensureViewerActive(s);
        s.createAudioPatchFromRange?.({ range: s.host?.editor?.activeRange?.() ?? null });
      },
    },
    {
      id: 'add-audio-volume-keyframe',
      category: 'Editing & Patches',
      label: 'Add volume keyframe at playhead',
      description: 'Insert a volume automation keyframe on the selected audio clip at the playhead (or Alt/Option+click curve)',
      shortcuts: [['Alt', 'Click']],
      keywords: 'audio volume keyframe automation duck fade gain curve playhead alt option',
      isEnabled: () => {
        if (!isWritable()) return false;
        const editor = studio?.host?.editor;
        if (editor?.promptForm?.hasDrafts?.()) return false;
        if (typeof editor?.promptDraftsReady === 'function' && Object.hasOwn(editor, 'promptDraftsReady')) {
          if (editor.promptDraftsReady() === false) return false;
        }
        const clips = Array.isArray(editor?.state?.audio_clips) ? editor.state.audio_clips : [];
        if (!clips.length) return false;
        const selectedSlot = editor?.audioLanes?.selected;
        const target = clips.find((c) => c.slot === selectedSlot) ?? clips[0];
        if (target && tracks.isAudioClipOnLockedTrack(editor?.state, target)) return false;
        const kfCount = Array.isArray(target?.volume_keyframes) ? target.volume_keyframes.length : 0;
        if (kfCount >= AUDIO_VOLUME_KEYFRAMES_MAX) return false;
        if (typeof editor?.audioLanes?._isPlayheadInClip === 'function') {
          const playheadFrame = studio?.currentPlayheadFrame?.() ?? editor?.playheadFrame ?? 0;
          if (!editor.audioLanes._isPlayheadInClip(target, playheadFrame)) return false;
        }
        return true;
      },
      run: (s) => {
        ensureViewerActive(s);
        const editor = s.host?.editor;
        if (editor?.promptDraftsReady?.() === false) return;
        const clips = Array.isArray(editor?.state?.audio_clips) ? editor.state.audio_clips : [];
        if (!clips.length) return;
        const selectedSlot = editor?.audioLanes?.selected;
        const target = clips.find((c) => c.slot === selectedSlot) ?? clips[0];
        if (!target) return;
        const playheadFrame = s.currentPlayheadFrame?.() ?? editor?.playheadFrame ?? 0;
        if (editor?.expandedTimeline?.active) {
          if (typeof editor.expandedTimeline.addAudioKeyframeAtPlayhead === 'function') {
            editor.expandedTimeline.addAudioKeyframeAtPlayhead(target.slot, { playheadFrame });
          } else {
            const added = addAudioClipKeyframeAtPlayhead(editor, target.slot, {
              playheadFrame,
              onCommit: () => commitAudioMixEdit(editor),
            });
            if (added && editor.expandedTimeline.audioTrack) {
              const live = (editor.state?.audio_clips ?? []).find((c) => c.slot === target.slot);
              highlightAudioKeyframeNode(editor.expandedTimeline.audioTrack, live, target.slot, { playheadFrame });
            }
          }
        } else if (typeof editor?.audioLanes?.addKeyframeAtPlayhead === 'function') {
          editor.audioLanes.addKeyframeAtPlayhead(target.slot, { playheadFrame });
        } else {
          addAudioClipKeyframeAtPlayhead(editor, target.slot, {
            playheadFrame,
            onCommit: () => commitAudioMixEdit(editor),
          });
        }
      },
    },
    {
      id: 'create-keyframe-patch',
      category: 'Editing & Patches',
      label: 'Create Fix Still Frame edit at playhead',
      description: 'Anchor a retouched keyframe guide inside the marked In/Out clip range',
      shortcuts: [],
      keywords: 'fix still frame keyframe retouch guide patch',
      isEnabled: () => Boolean(studio?._canQuickCreateRangePatch?.({ readOnly: !isWritable() })),
      run: (s) => {
        ensureViewerActive(s);
        s.createKeyframePatchFromRange?.({
          range: s.host?.editor?.activeRange?.() ?? null,
          frame: s.currentPlayheadFrame?.() ?? 0,
        });
      },
    },
    {
      id: 'insert-freeze',
      category: 'Editing & Patches',
      label: 'Insert freeze frame at playhead',
      description: 'Insert a 1-second held freeze frame at the current playhead moment',
      shortcuts: [],
      keywords: 'freeze frame hold still pause playhead',
      isEnabled: () => isWritable(),
      run: (s) => { ensureViewerActive(s); s.insertFreezeAtPlayhead?.(); },
    },
    {
      id: 'open-rough-cut-advisor',
      category: 'Editing & Patches',
      label: 'Open Rough-Cut Advisor',
      description: 'Analyze shot pacing, frozen cut seams, and dead air with zero-GPU trims',
      shortcuts: [],
      keywords: 'rough cut advisor pacing trim rhythm frozen seams dead air assistant',
      isEnabled: () => checkAssistant('rough-cut').enabled,
      disabledReason: () => checkAssistant('rough-cut').reason,
      run: (s) => { s.openRoughCutAdvisor?.(); },
    },
    {
      id: 'open-cutaway-assistant',
      category: 'Editing & Patches',
      label: 'Open Cutaway / B-Roll Assistant',
      description: 'Insert a motivated reaction, prop insert, or seam-cover cutaway video layer',
      shortcuts: [],
      keywords: 'cutaway b-roll broll reaction prop insert video layer assistant',
      isEnabled: () => checkAssistant('cutaway').enabled,
      disabledReason: () => checkAssistant('cutaway').reason,
      run: (s) => { s.openCutawayAssistant?.(); },
    },
    {
      id: 'open-transcript-panel',
      category: 'Editing & Patches',
      label: 'Open Transcript Panel',
      description: 'Search timed text dialogue, jump to words, and export conformed subtitles',
      shortcuts: [],
      keywords: 'transcript panel timed text dialogue search subtitles srt vtt whisper assistant',
      isEnabled: () => checkAssistant('transcript-panel').enabled,
      disabledReason: () => checkAssistant('transcript-panel').reason,
      run: (s) => { s.openTranscriptPanel?.(); },
    },
    {
      id: 'open-beat-edit',
      category: 'Editing & Patches',
      label: 'Open Beat-Edit Controls',
      description: 'Detect audio tempo, stamp beat markers, and conform cuts to musical beats',
      shortcuts: [],
      keywords: 'beat edit controls audio beats snap cuts conform tempo bpm markers assistant',
      isEnabled: () => checkAssistant('beat-edit').enabled,
      disabledReason: () => checkAssistant('beat-edit').reason,
      run: (s) => { s.openBeatEditControls?.(); },
    },

    // 4. Project & View
    {
      id: 'view-full-video',
      category: 'Project & View',
      label: 'Switch viewer to Full sequence',
      description: 'Watch the full timeline sequence in the Studio viewer',
      shortcuts: [],
      keywords: 'full video sequence movie viewer timeline',
      isEnabled: () => Boolean(studio && !studio.fullButton?.disabled),
      run: (s) => { s.backToViewer?.(); s.openFullView?.(); },
    },
    {
      id: 'view-clip-take',
      category: 'Project & View',
      label: 'Switch viewer to active Clip take',
      description: 'Watch only the selected clip’s active take in the Studio viewer',
      shortcuts: [],
      keywords: 'clip take single shot active viewer',
      isEnabled: () => hasBoxes(),
      run: (s) => { s.backToViewer?.(); s.setView?.('take'); },
    },
    {
      id: 'toggle-expanded-timeline',
      category: 'Project & View',
      label: 'Toggle expanded timeline',
      description: 'Expand or minimize the full-screen multi-lane timeline workspace',
      shortcuts: [],
      keywords: 'expand minimize maximize timeline full height',
      isEnabled: () => Boolean(studio?.host?.editor),
      run: (s) => s.setTimelineExpanded?.(s.focusPage ? true : !s.isTimelineExpanded?.()),
    },
    {
      id: 'zoom-in',
      category: 'Project & View',
      label: 'Zoom timeline in',
      description: 'Magnify the timeline ruler and clip lanes around the center',
      shortcuts: [['Ctrl', 'Scroll']],
      keywords: 'zoom in magnify scale timeline',
      isEnabled: () => Boolean(studio && !studio.zoomIn?.disabled),
      run: (s) => s.zoomBy?.(1.25),
    },
    {
      id: 'zoom-out',
      category: 'Project & View',
      label: 'Zoom timeline out',
      description: 'Zoom the timeline ruler and clip lanes out',
      shortcuts: [],
      keywords: 'zoom out shrink scale timeline',
      isEnabled: () => Boolean(studio && !studio.zoomOut?.disabled),
      run: (s) => s.zoomBy?.(1 / 1.25),
    },
    {
      id: 'zoom-fit',
      category: 'Project & View',
      label: 'Fit timeline to panel (100%)',
      description: 'Reset timeline zoom to fit the full sequence width',
      shortcuts: [],
      keywords: 'zoom fit reset 100% overview',
      isEnabled: () => Boolean(studio && !studio.zoomFit?.disabled),
      run: (s) => s.setZoom?.(1),
    },
    {
      id: 'open-story',
      category: 'Project & View',
      label: 'Open Story workspace',
      description: 'Edit story brief, living outline beats, script, and saved checkpoints',
      shortcuts: [],
      keywords: 'story brief outline beats script ai',
      isEnabled: () => Boolean(studio?.host),
      run: (s) => s.openFocus?.('story'),
    },
    {
      id: 'open-checkpoint-diff',
      category: 'Project & View',
      label: 'Open Checkpoint Diff',
      description: 'Compare and cherry-pick clips, prompts, Cast, or Story from saved checkpoints or .h3c files',
      shortcuts: [],
      keywords: 'checkpoint diff snapshot compare cherry-pick versions restore h3c assistant',
      isEnabled: () => checkAssistant('checkpoint-diff').enabled,
      disabledReason: () => checkAssistant('checkpoint-diff').reason,
      run: (s) => { s.openCheckpointDiff?.(); },
    },
    {
      id: 'open-cast',
      category: 'Project & View',
      label: 'Open Cast workspace',
      description: 'Manage characters, places, looks, and visual bible references',
      shortcuts: [],
      keywords: 'cast characters places looks bible style',
      isEnabled: () => Boolean(studio?.host),
      run: (s) => s.openFocus?.('cast'),
    },
    {
      id: 'open-references',
      category: 'Project & View',
      label: 'Open References workspace',
      description: 'Browse and manage project Pictures and RefMods',
      shortcuts: [],
      keywords: 'references pictures refmods assets media',
      isEnabled: () => Boolean(studio?.host),
      run: (s) => s.openFocus?.('assets'),
    },
    {
      id: 'open-project-settings',
      category: 'Project & View',
      label: 'Open Project settings & checkpoints',
      description: 'Configure shared prompt, chain settings, autosave, and project exports',
      shortcuts: [],
      keywords: 'project settings shared prompt checkpoints autosave',
      isEnabled: () => Boolean(studio?.host),
      run: (s) => s.openFocus?.('project'),
    },
    {
      id: 'open-history',
      category: 'Project & View',
      label: 'Open Undo History',
      description: 'Inspect and jump to earlier or later timeline undo history states',
      shortcuts: [],
      keywords: 'undo history timeline redo states versions',
      isEnabled: () => Boolean(studio?.host),
      run: (s) => s.openHistory?.(),
    },
    {
      id: 'download-diagnostics',
      category: 'Project & View',
      label: 'Download diagnostics bundle',
      description: 'Download a redacted JSON diagnostics bundle for troubleshooting',
      shortcuts: [],
      keywords: 'diagnostics bundle support logs bug report troubleshoot',
      isEnabled: () => Boolean(studio?.downloadDiagnostics),
      run: (s) => s.downloadDiagnostics?.(),
    },
  ];

  // Preserve canonical 4-category ordering with keymap-backed commands first in each category.
  const combined = [];
  for (const cat of SHORTCUT_CATEGORIES) {
    for (const cmd of keymapCommands) {
      if (cmd.category === cat) combined.push(cmd);
    }
    for (const cmd of paletteOnlyCommands) {
      if (cmd.category === cat) combined.push(cmd);
    }
  }
  for (const cmd of keymapCommands) {
    if (!SHORTCUT_CATEGORIES.includes(cmd.category)) combined.push(cmd);
  }
  return combined;
}

export function buildTakeCompareCommands() {
  const descriptions = {
    tcTogglePlay: 'Play or pause synchronized A/B take playback',
    tcStepPrevFrame: 'Step comparison backward by 1 frame',
    tcStepNextFrame: 'Step comparison forward by 1 frame',
    tcStepPrevGrid: 'Step comparison backward by 17 frames (H3 latent grid)',
    tcStepNextGrid: 'Step comparison forward by 17 frames (H3 latent grid)',
    tcToggleLoop: 'Toggle looping over the comparison range',
    tcToggleLeadIn: 'Toggle continuity lead-in pre-roll before Take A/B',
    tcToggleMute: 'Mute or restore Take A audio playback',
    tcFlipAB: 'Rapidly flip between Take A and Take B',
    tcSwapAB: 'Swap which take is assigned to A and B',
    tcModeSide: 'Switch Take Compare to Side-by-Side 2-up layout',
    tcModeWipe: 'Switch Take Compare to Split-Wipe curtain layout',
    tcModeFlip: 'Switch Take Compare to Rapid Flip layout',
    tcMarkIn: 'Mark comparison range In point at playhead',
    tcMarkOut: 'Mark comparison range Out point at playhead',
    tcClearRange: 'Clear comparison In/Out range markers',
  };
  return Object.values(DEFAULT_KEYMAP)
    .filter((entry) => entry.scope === 'takeCompare')
    .map((entry) => ({
      id: `tc-${entry.id}`,
      category: entry.category,
      label: entry.label,
      description: descriptions[entry.id] ?? '',
      shortcuts: [],
      action: entry.id,
      scope: 'takeCompare',
      keywords: `take compare ${entry.label.toLowerCase()} ${entry.category.toLowerCase()}`,
      isEnabled: () => false,
      run: null,
    }));
}

function fuzzySubsequenceScore(needle, haystack) {
  if (needle.length < 2 || needle.length > haystack.length) return 0;
  let nIdx = 0;
  let firstMatch = -1;
  let lastMatch = -1;
  let boundaryHits = 0;
  let consecutiveHits = 0;
  for (let hIdx = 0; hIdx < haystack.length && nIdx < needle.length; hIdx += 1) {
    if (haystack[hIdx] !== needle[nIdx]) continue;
    if (firstMatch < 0) firstMatch = hIdx;
    if (lastMatch === hIdx - 1) consecutiveHits += 1;
    const prevCh = hIdx === 0 ? ' ' : haystack[hIdx - 1];
    if (prevCh === ' ' || prevCh === '/' || prevCh === '-' || prevCh === '(') boundaryHits += 1;
    lastMatch = hIdx;
    nIdx += 1;
  }
  if (nIdx < needle.length) return 0;
  const span = lastMatch - firstMatch + 1;
  // Require tight clustering or word-boundary initials so random letters do not match unrelated sentences.
  if (boundaryHits + consecutiveHits < Math.ceil(needle.length * 0.6) && span > needle.length * 3) {
    return 0;
  }
  return Math.max(40, 140 + boundaryHits * 18 + consecutiveHits * 14 - Math.max(0, span - needle.length) * 3);
}

function scoreSingleToken(token, cmd) {
  const label = cmd.label.toLowerCase();
  const category = cmd.category.toLowerCase();
  const desc = (cmd.description || '').toLowerCase();
  const keywords = (cmd.keywords || '').toLowerCase();
  const shortcutStrings = (cmd.shortcuts || []).map((combo) => combo.join('+').toLowerCase());
  const singleKeys = (cmd.shortcuts || []).flat().map((k) => k.toLowerCase());

  if (shortcutStrings.includes(token) || singleKeys.includes(token)) return 1000;
  if (label === token) return 900;
  if (label.startsWith(token)) return 650;

  const words = label.split(/[\s/()+-]+/).filter(Boolean);
  if (words.some((w) => w.startsWith(token))) return 520;
  if (label.includes(token)) return 380;
  if (shortcutStrings.some((s) => s.includes(token))) return 320;
  if (keywords.split(/\s+/).some((w) => w.startsWith(token))) return 280;
  if (category.includes(token) || keywords.includes(token) || desc.includes(token)) return 210;

  const fuzzyLabel = fuzzySubsequenceScore(token, label);
  if (fuzzyLabel > 0) return fuzzyLabel;
  return 0;
}

/**
 * Filters and scores Studio commands against a live search query, preserving the 4 NLE
 * category groupings and identifying the top-ranked command to highlight for `Enter`.
 */
export function filterStudioCommands(commands, query = '') {
  const raw = String(query ?? '').trim().toLowerCase();
  const tokens = raw ? raw.split(/\s+/).filter(Boolean) : [];
  if (!tokens.length) {
    const items = commands.map((cmd, index) => ({
      command: cmd,
      enabled: typeof cmd.isEnabled === 'function' ? Boolean(cmd.isEnabled()) : true,
      score: 100 - index * 0.01,
    }));
    const best = items.find((item) => item.enabled) ?? items[0] ?? null;
    return { items, bestId: best?.command.id ?? null };
  }

  const matched = [];
  commands.forEach((cmd, index) => {
    let total = 0;
    for (const token of tokens) {
      const s = scoreSingleToken(token, cmd);
      if (s <= 0) return;
      total += s;
    }
    const enabled = typeof cmd.isEnabled === 'function' ? Boolean(cmd.isEnabled()) : true;
    matched.push({
      command: cmd,
      enabled,
      score: total + (enabled ? 5 : 0) - index * 0.01,
    });
  });

  let best = null;
  for (const entry of matched) {
    if (!best || (entry.enabled && !best.enabled) || (entry.enabled === best.enabled && entry.score > best.score)) {
      best = entry;
    }
  }
  return { items: matched, bestId: best?.command.id ?? null };
}

// ============================================================================
// Searchable Keyboard Shortcuts & Command Palette Modal
// ============================================================================

export class ShortcutsModal {
  constructor(studio) {
    injectStyle();
    this.studio = studio;
    this.isOpen = false;
    this.query = '';
    this.scope = 'studio';
    this.activeId = null;
    this.capturingActionId = null;
    this.pendingConflict = null;
    this._visibleItems = [];
    this._rowById = new Map();
    this._returnFocus = null;
    this._seenEvents = new WeakSet();

    const dialog = this.dialog = el('dialog', 'h3c-dialog h3cx-shortcuts h3c-shortcuts-dialog');
    dialog.setAttribute('data-h3c-surface', '');
    dialog.tabIndex = -1;
    dialog.setAttribute('role', 'dialog');
    dialog.setAttribute('aria-modal', 'true');
    dialog.setAttribute('aria-labelledby', 'h3cx-shortcuts-title');
    this._focusManager = createModalFocusManager({
      container: () => this.dialog,
      initialFocus: () => this.searchInput,
      restoreFocus: false,
    });

    const header = el('div', 'h3c-dialog-head h3cx-shortcuts-header');
    const titleRow = el('div', 'h3cx-shortcuts-head');
    const title = el('h2', 'h3c-dialog-title', 'Keyboard shortcuts & commands');
    title.id = 'h3cx-shortcuts-title';

    const headActions = el('div', 'h3cx-shortcuts-head-actions');
    const exportBtn = this.exportJsonButton = el('button', 'h3c-sc-header-btn h3c-sc-export-btn', 'Export JSON');
    exportBtn.type = 'button';
    exportBtn.title = 'Export current keymap preset and custom overrides as JSON';
    exportBtn.addEventListener('click', (event) => {
      event.preventDefault();
      event.stopPropagation();
      this.exportKeymap();
    });

    const importInput = this.importFileInput = el('input', 'h3c-sc-import-input');
    importInput.type = 'file';
    importInput.accept = '.json,application/json';
    importInput.hidden = true;
    importInput.setAttribute('aria-hidden', 'true');
    importInput.tabIndex = -1;
    importInput.addEventListener('change', async () => {
      const file = importInput.files?.[0];
      importInput.value = '';
      if (!file) return;
      try {
        const text = typeof file.text === 'function' ? await file.text() : String(file);
        this.importKeymapText(text);
      } catch {
        this._announceStatus('Could not read the selected keymap file.', { error: true });
      }
    });

    const importBtn = this.importJsonButton = el('button', 'h3c-sc-header-btn h3c-sc-import-btn', 'Import JSON');
    importBtn.type = 'button';
    importBtn.title = 'Import a saved JSON keymap file';
    importBtn.addEventListener('click', (event) => {
      event.preventDefault();
      event.stopPropagation();
      importInput.click?.();
    });

    const resetAllBtn = this.resetPresetButton = el('button', 'h3c-sc-header-btn h3c-sc-reset-preset-btn', 'Reset to preset');
    resetAllBtn.type = 'button';
    resetAllBtn.title = 'Clear all custom shortcut overrides and restore the active preset';
    resetAllBtn.addEventListener('click', (event) => {
      event.preventDefault();
      event.stopPropagation();
      this.cancelCapture();
      this.pendingConflict = null;
      this._resetAllToPreset();
    });

    this.diagnosticsButton = null;

    const closeBtn = this.closeButton = el('button', 'h3c-dialog-close h3c-sc-close', '×');
    closeBtn.type = 'button';
    closeBtn.title = 'Close keyboard shortcuts & command palette (Esc)';
    closeBtn.setAttribute('aria-label', 'Close keyboard shortcuts');
    closeBtn.addEventListener('click', (event) => {
      event.preventDefault();
      event.stopPropagation();
      this.close();
    });

    headActions.append(exportBtn, importBtn, resetAllBtn, closeBtn, importInput);
    titleRow.append(title, headActions);

    const diagStatus = this.diagnosticsStatus = el('p', 'h3cx-shortcuts-diagnostics-status');
    diagStatus.hidden = true;
    diagStatus.setAttribute('role', 'status');
    diagStatus.setAttribute('aria-live', 'polite');

    // Controls Row 1: Keymap preset dropdown + Scope tabs (Studio / Take Compare)
    const controlsRow = el('div', 'h3c-sc-controls-row');
    const presetWrap = el('div', 'h3c-sc-preset-wrap');
    const presetLabel = el('label', 'h3c-sc-preset-label', 'Keymap preset');
    presetLabel.htmlFor = 'h3c-sc-preset-select';
    presetLabel.setAttribute('for', 'h3c-sc-preset-select');
    const presetSelect = this.presetSelect = el('select', 'h3c-sc-preset-select');
    presetSelect.id = 'h3c-sc-preset-select';
    presetSelect.setAttribute('aria-label', 'Keymap preset');
    for (const preset of KEYMAP_PRESET_OPTIONS) {
      const opt = el('option', null, preset.label);
      opt.value = preset.id;
      opt.dataset.baseLabel = preset.label;
      presetSelect.append(opt);
    }
    presetSelect.addEventListener('change', (event) => {
      event.stopPropagation?.();
      this.cancelCapture();
      this.pendingConflict = null;
      this._applyPreset(presetSelect.value);
    });
    presetWrap.append(presetLabel, presetSelect);

    const scopeTabs = this.scopeTabsEl = el('div', 'h3c-sc-scope-tabs');
    scopeTabs.setAttribute('role', 'tablist');
    scopeTabs.setAttribute('aria-label', 'Shortcut scope');
    this.scopeTabButtons = {};
    for (const [scopeId, label] of [['studio', 'Studio'], ['takeCompare', 'Take Compare']]) {
      const tab = el('button', 'h3c-sc-scope-tab', label);
      tab.type = 'button';
      tab.setAttribute('role', 'tab');
      tab.dataset.scope = scopeId;
      tab.setAttribute('aria-selected', scopeId === this.scope ? 'true' : 'false');
      tab.tabIndex = scopeId === this.scope ? 0 : -1;
      tab.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        this.setScope(scopeId);
      });
      tab.addEventListener('keydown', (event) => {
        if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
          event.preventDefault();
          event.stopPropagation();
          const nextScope = scopeId === 'studio' ? 'takeCompare' : 'studio';
          this.setScope(nextScope);
          this.scopeTabButtons?.[nextScope]?.focus?.({ preventScroll: true });
        }
      });
      scopeTabs.append(tab);
      this.scopeTabButtons[scopeId] = tab;
    }
    controlsRow.append(presetWrap, scopeTabs);

    // Controls Row 2: Character shortcuts mode radio group (WCAG 2.2 SC 2.1.4)
    const modeBar = el('div', 'h3cx-shortcuts-mode');
    const modeLabel = el('span', 'h3cx-shortcuts-mode-label', 'Character shortcuts');
    modeLabel.id = 'h3cx-shortcuts-mode-label';
    const modeGroup = this.modeGroup = el('div', 'h3cx-shortcuts-mode-group');
    const modeButtons = [];
    for (const option of SHORTCUT_MODE_OPTIONS) {
      const modeBtn = el('button', 'h3cx-shortcuts-mode-btn', option.label);
      modeBtn.type = 'button';
      modeBtn.title = option.description;
      modeBtn.dataset.shortcutMode = option.id;
      modeBtn.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        this.studio?.setShortcutMode?.(option.id);
      });
      modeGroup.append(modeBtn);
      modeButtons.push({ key: option.id, radio: modeBtn });
    }
    this.modeRadio = wireRadioGroup({
      container: modeGroup,
      items: modeButtons,
      activeKey: this._currentShortcutMode(),
      onSelect: (nextMode) => this.studio?.setShortcutMode?.(nextMode),
    });
    modeGroup.setAttribute('aria-labelledby', modeLabel.id);
    modeBar.append(modeLabel, modeGroup);

    const liveStatus = this.liveStatusEl = el('p', 'h3c-sc-live-status');
    liveStatus.hidden = true;
    liveStatus.setAttribute('role', 'status');
    liveStatus.setAttribute('aria-live', 'polite');

    const note = this.noteEl = el('p', 'h3cx-note', shortcutsDialogNote(this._currentShortcutPrefs()));

    const head = el('div', 'h3c-sc-head');
    const searchWrap = el('div', 'h3c-sc-search-wrap');
    const searchIcon = el('span', 'h3c-sc-search-icon');
    searchIcon.setAttribute('aria-hidden', 'true');
    searchIcon.append(icon('search'));
    const searchInput = this.searchInput = el('input', 'h3c-sc-search');
    searchInput.type = 'text';
    searchInput.placeholder = 'Search NLE commands or shortcuts (e.g. split, seam loop, 17 frames)…';
    searchInput.setAttribute('aria-label', 'Search keyboard shortcuts and commands');
    searchInput.setAttribute('autocomplete', 'off');
    searchInput.setAttribute('spellcheck', 'false');
    searchInput.addEventListener('input', () => {
      this.setQuery(searchInput.value);
    });
    searchInput.addEventListener('focus', () => {
      if (this.capturingActionId) {
        this.cancelCapture({ restoreFocus: false });
      }
    });

    const clearSearchBtn = this.clearSearchButton = el('button', 'h3c-sc-search-clear', '×');
    clearSearchBtn.type = 'button';
    clearSearchBtn.hidden = true;
    clearSearchBtn.title = 'Clear search';
    clearSearchBtn.setAttribute('aria-label', 'Clear search');
    clearSearchBtn.addEventListener('click', (event) => {
      event.preventDefault();
      event.stopPropagation();
      this.setQuery('');
      this.searchInput.focus?.({ preventScroll: true });
    });

    searchWrap.append(searchIcon, searchInput, clearSearchBtn);
    head.append(searchWrap);
    header.append(titleRow, diagStatus, controlsRow, modeBar, liveStatus, note, head);

    this.bodyEl = el('div', 'h3c-dialog-body h3cx-shortcuts-body h3c-sc-body');
    this.bodyEl.tabIndex = 0;
    this.bodyEl.setAttribute('tabindex', '0');
    this.bodyEl.setAttribute('role', 'region');
    this.bodyEl.setAttribute('aria-label', 'Keyboard shortcuts list');
    this.gridEl = el('div', 'h3cx-shortcuts-grid h3c-sc-grid');
    this.bodyEl.append(this.gridEl);

    const foot = el('div', 'h3c-sc-foot');
    const hints = el('span', 'h3c-sc-foot-hints', 'Click any keycap to rebind · Esc to cancel capture · Backspace to unbind');
    this.footTipEl = el('span', 'h3c-sc-foot-tip', this._footerTipText());
    foot.append(hints, this.footTipEl);

    dialog.append(header, this.bodyEl, foot);

    this._onCaptureKeyDown = (event) => this._handleKeyDown(event);
    dialog.addEventListener('keydown', this._onCaptureKeyDown);
    dialog.addEventListener('cancel', (event) => {
      event.preventDefault?.();
      event.stopPropagation?.();
      if (this.capturingActionId) {
        this.cancelCapture();
        return;
      }
      this.close();
    });
    dialog.addEventListener('click', (event) => {
      if (event.target === dialog) {
        event.preventDefault?.();
        event.stopPropagation?.();
        this.close();
        return;
      }
      if (this.capturingActionId && !event.target?.closest?.('.h3c-sc-keycap-btn')) {
        this.cancelCapture({ restoreFocus: false });
      }
      const tag = String(event.target?.tagName || '').toUpperCase();
      if (tag !== 'INPUT' && tag !== 'BUTTON' && tag !== 'SELECT' && !event.target?.closest?.('button, input, select')) {
        this.searchInput.focus?.({ preventScroll: true });
      }
    });
    this._syncPresetControl();
    this.render({ resetSelection: true });
  }

  _currentShortcutPrefs() {
    if (typeof this.studio?.getShortcutPrefs === 'function') return this.studio.getShortcutPrefs();
    return resolvePrefsInput(this.studio?.shortcutPrefs ?? loadShortcutPrefs());
  }

  _currentShortcutMode() {
    return this._currentShortcutPrefs().mode;
  }

  isCapturing() {
    return Boolean(this.capturingActionId);
  }

  _announceStatus(message, { error = false } = {}) {
    if (!this.liveStatusEl) return;
    const text = String(message ?? '').trim();
    setText(this.liveStatusEl, text);
    this.liveStatusEl.hidden = !text;
    this.liveStatusEl.classList.toggle('is-error', Boolean(error));
    if (text) this.studio?.announcer?.announce?.(text);
  }

  _footerTipText(prefs = this._currentShortcutPrefs()) {
    const resolved = resolvePrefsInput(prefs);
    const helpHint = formatShortcutHint('help', resolved);
    if (resolved.mode === 'off' && !helpHint) return 'Open anytime with Ctrl+/';
    if (helpHint) return `Open anytime with ${helpHint} or Ctrl+/`;
    return 'Open anytime with Ctrl+/';
  }

  _syncPresetControl(prefs = this._currentShortcutPrefs()) {
    const resolved = resolvePrefsInput(prefs);
    const modified = hasCustomOverrides(resolved);
    if (this.presetSelect) {
      for (const opt of this.presetSelect.options ?? this.presetSelect.childNodes ?? []) {
        const base = opt.dataset?.baseLabel ?? KEYMAP_PRESETS[opt.value]?.label ?? opt.textContent;
        setText(opt, opt.value === resolved.presetId && modified ? `${base} (Modified)` : base);
      }
      this.presetSelect.value = resolved.presetId;
    }
    if (this.resetPresetButton) {
      this.resetPresetButton.disabled = !modified;
    }
  }

  syncShortcutPrefs(prefs = this._currentShortcutPrefs()) {
    const resolved = resolvePrefsInput(prefs);
    this.modeRadio?.sync?.(resolved.mode);
    this._syncPresetControl(resolved);
    setText(this.noteEl, shortcutsDialogNote(resolved));
    setText(this.footTipEl, this._footerTipText(resolved));
    this.render({ resetSelection: false });
  }

  syncShortcutMode(mode = this._currentShortcutMode()) {
    const current = this._currentShortcutPrefs();
    this.syncShortcutPrefs({ ...current, mode: normalizeShortcutMode(mode) });
  }

  setScope(scope) {
    const next = scope === 'takeCompare' ? 'takeCompare' : 'studio';
    if (this.scope === next) return;
    this.cancelCapture();
    this.pendingConflict = null;
    this.scope = next;
    for (const [id, tab] of Object.entries(this.scopeTabButtons ?? {})) {
      const selected = id === next;
      tab.setAttribute('aria-selected', selected ? 'true' : 'false');
      tab.tabIndex = selected ? 0 : -1;
    }
    this.render({ resetSelection: true });
  }

  _applyPreset(presetId) {
    const nextPreset = normalizePresetId(presetId);
    const label = KEYMAP_PRESETS[nextPreset]?.label ?? nextPreset;
    if (typeof this.studio?.setShortcutPreset === 'function') {
      this.studio.setShortcutPreset(nextPreset, { announce: false });
    } else {
      const current = this._currentShortcutPrefs();
      saveShortcutPrefs({ ...current, presetId: nextPreset, overrides: {} });
    }
    this.syncShortcutPrefs();
    this._announceStatus(`Switched keymap preset to ${label}.`);
  }

  _saveOverride(actionId, binding, announcement = '') {
    if (typeof this.studio?.setShortcutOverride === 'function') {
      this.studio.setShortcutOverride(actionId, binding, { announce: false });
    } else {
      const current = this._currentShortcutPrefs();
      const nextOverrides = { ...current.overrides };
      if (binding === undefined) delete nextOverrides[actionId];
      else nextOverrides[actionId] = binding;
      saveShortcutPrefs({ ...current, overrides: nextOverrides });
    }
    this.syncShortcutPrefs();
    if (announcement) this._announceStatus(announcement);
  }

  _resetAction(actionId) {
    const action = Object.prototype.hasOwnProperty.call(DEFAULT_KEYMAP, actionId) ? DEFAULT_KEYMAP[actionId] : null;
    if (!action) return;
    if (this.capturingActionId === actionId) this.capturingActionId = null;
    if (this.pendingConflict?.actionId === actionId) this.pendingConflict = null;
    if (typeof this.studio?.resetShortcutOverride === 'function') {
      this.studio.resetShortcutOverride(actionId, { announce: false });
    } else {
      const current = this._currentShortcutPrefs();
      const nextOverrides = { ...current.overrides };
      delete nextOverrides[actionId];
      saveShortcutPrefs({ ...current, overrides: nextOverrides });
    }
    this.syncShortcutPrefs();
    this._announceStatus(`Reset ${action.label} to active preset.`);
  }

  _resetAllToPreset() {
    const current = this._currentShortcutPrefs();
    const label = KEYMAP_PRESETS[current.presetId]?.label ?? current.presetId;
    if (typeof this.studio?.resetShortcutsToPreset === 'function') {
      this.studio.resetShortcutsToPreset({ announce: false });
    } else {
      saveShortcutPrefs({ ...current, overrides: {} });
    }
    this.syncShortcutPrefs();
    this._announceStatus(`Reset all shortcuts to ${label}.`);
  }

  startCapture(actionId) {
    const action = Object.prototype.hasOwnProperty.call(DEFAULT_KEYMAP, actionId) ? DEFAULT_KEYMAP[actionId] : null;
    if (!action || action.remappable === false) return false;
    this.pendingConflict = null;
    this.capturingActionId = actionId;
    this.render({ resetSelection: false });
    const keycapBtn = this.gridEl?.querySelector?.(`[data-keycap-action="${actionId}"]`);
    keycapBtn?.focus?.({ preventScroll: true });
    this._announceStatus(`Press a new key or shortcut for ${action.label}. Press Esc to cancel or Backspace to unbind.`);
    return true;
  }

  cancelCapture({ announce = true, restoreFocus = true } = {}) {
    if (!this.capturingActionId) return false;
    const prevId = this.capturingActionId;
    this.capturingActionId = null;
    this.render({ resetSelection: false });
    if (restoreFocus) {
      const keycapBtn = this.gridEl?.querySelector?.(`[data-keycap-action="${prevId}"]`);
      keycapBtn?.focus?.({ preventScroll: true });
    }
    if (announce) this._announceStatus('Key capture cancelled.');
    return true;
  }

  _applyCapturedBinding(actionId, binding) {
    const action = Object.prototype.hasOwnProperty.call(DEFAULT_KEYMAP, actionId) ? DEFAULT_KEYMAP[actionId] : null;
    if (!action || action.remappable === false) return false;
    const prefs = this._currentShortcutPrefs();
    const conflicts = findBindingConflicts(actionId, binding, prefs, action.scope);
    this.capturingActionId = null;
    const formatted = formatBindingKeys(binding, 'single').keys.join('+');
    if (conflicts.length > 0) {
      this.pendingConflict = {
        actionId,
        scope: action.scope,
        binding,
        conflicts,
      };
      this.render({ resetSelection: false });
      const firstConflict = conflicts[0];
      this._announceStatus(`${formatted} is already assigned to ${firstConflict.label}. Choose Swap, Reassign, or Cancel.`);
      return false;
    }
    this.pendingConflict = null;
    this._saveOverride(actionId, binding, `${action.label} bound to ${formatted}.`);
    return true;
  }

  resolveConflict(resolution) {
    const conflict = this.pendingConflict;
    if (!conflict) return false;
    const { actionId, binding, conflicts } = conflict;
    const action = Object.prototype.hasOwnProperty.call(DEFAULT_KEYMAP, actionId) ? DEFAULT_KEYMAP[actionId] : null;
    const targetConflict = conflicts[0];
    this.pendingConflict = null;
    if (resolution === 'cancel' || !action || !targetConflict) {
      this.render({ resetSelection: false });
      this._announceStatus('Shortcut conflict cancelled.');
      return true;
    }
    const prefs = this._currentShortcutPrefs();
    const prevBinding = getEffectiveBinding(actionId, prefs).binding;
    const nextOverrides = { ...prefs.overrides };
    nextOverrides[actionId] = binding;
    if (resolution === 'swap') {
      nextOverrides[targetConflict.actionId] = prevBinding ?? null;
    } else if (resolution === 'reassign') {
      for (const c of conflicts) {
        if (c.remappable) nextOverrides[c.actionId] = null;
      }
    }
    if (typeof this.studio?.setShortcutPrefs === 'function') {
      this.studio.setShortcutPrefs({ ...prefs, overrides: nextOverrides }, { announce: false });
    } else {
      saveShortcutPrefs({ ...prefs, overrides: nextOverrides });
    }
    this.syncShortcutPrefs();
    const formatted = formatBindingKeys(binding, 'single').keys.join('+');
    if (resolution === 'swap') {
      this._announceStatus(`Swapped ${formatted} with ${targetConflict.label}.`);
    } else {
      this._announceStatus(`Reassigned ${formatted} to ${action.label}.`);
    }
    return true;
  }

  exportKeymap() {
    const prefs = this._currentShortcutPrefs();
    const json = exportKeymapJson(prefs);
    try {
      if (typeof Blob !== 'undefined' && typeof URL !== 'undefined' && typeof URL.createObjectURL === 'function') {
        const blob = new Blob([json], { type: 'application/json' });
        const href = URL.createObjectURL(blob);
        const link = el('a');
        link.href = href;
        link.download = `h3-continuity-keymap-${prefs.presetId}.json`;
        document.body?.append?.(link);
        link.click?.();
        link.remove?.();
        URL.revokeObjectURL?.(href);
      }
    } catch {
      /* headless or restricted environment */
    }
    this._announceStatus('Exported keymap JSON.');
    return json;
  }

  importKeymapText(rawText) {
    const current = this._currentShortcutPrefs();
    const result = parseKeymapJson(rawText, { fallbackMode: current.mode });
    if (!result.ok) {
      this._announceStatus(result.error, { error: true });
      return result;
    }
    this.cancelCapture({ announce: false });
    this.pendingConflict = null;
    if (typeof this.studio?.setShortcutPrefs === 'function') {
      this.studio.setShortcutPrefs(result.prefs, { announce: false });
    } else {
      saveShortcutPrefs(result.prefs);
    }
    this.syncShortcutPrefs();
    const label = KEYMAP_PRESETS[result.prefs.presetId]?.label ?? result.prefs.presetId;
    const count = Object.keys(result.prefs.overrides).length;
    this._announceStatus(`Imported keymap (${label}${count ? `, ${count} override${count === 1 ? '' : 's'}` : ''}).`);
    return result;
  }

  _attachGlobalCaptureListeners() {
    this._detachGlobalCaptureListeners();
    const winTarget = typeof globalThis.addEventListener === 'function' ? globalThis : null;
    const docTarget = (typeof document !== 'undefined' && typeof document.addEventListener === 'function') ? document : null;
    if (winTarget) winTarget.addEventListener('keydown', this._onCaptureKeyDown, true);
    if (docTarget && docTarget !== winTarget) docTarget.addEventListener('keydown', this._onCaptureKeyDown, true);
    this._boundWinTarget = winTarget;
    this._boundDocTarget = docTarget && docTarget !== winTarget ? docTarget : null;
  }

  _detachGlobalCaptureListeners() {
    if (this._boundWinTarget && typeof this._boundWinTarget.removeEventListener === 'function') {
      this._boundWinTarget.removeEventListener('keydown', this._onCaptureKeyDown, true);
    }
    if (this._boundDocTarget && typeof this._boundDocTarget.removeEventListener === 'function') {
      this._boundDocTarget.removeEventListener('keydown', this._onCaptureKeyDown, true);
    }
    this._boundWinTarget = null;
    this._boundDocTarget = null;
  }

  destroy() {
    this.close({ restoreFocus: false });
    this._detachGlobalCaptureListeners();
  }

  open({ initialQuery = '' } = {}) {
    if (this.isOpen) {
      if (initialQuery) this.setQuery(initialQuery);
      this.searchInput.focus?.({ preventScroll: true });
      return;
    }
    this._returnFocus = typeof document !== 'undefined' ? document.activeElement : null;
    this.isOpen = true;
    this.capturingActionId = null;
    this.pendingConflict = null;
    this.query = String(initialQuery ?? '');
    this.searchInput.value = this.query;
    if (this.clearSearchButton) this.clearSearchButton.hidden = !this.query;
    if (this.liveStatusEl) {
      setText(this.liveStatusEl, '');
      this.liveStatusEl.hidden = true;
    }

    const mount = this.studio?.root ?? (typeof document !== 'undefined' ? document.body : null);
    if (mount && this.dialog.parentNode !== mount) {
      mount.append(this.dialog);
    }

    if (typeof this.dialog.showModal === 'function') {
      try {
        if (!this.dialog.open) this.dialog.showModal();
      } catch {
        this.dialog.open = true;
        this.dialog.setAttribute('open', '');
      }
    } else {
      this.dialog.open = true;
      this.dialog.setAttribute('open', '');
    }

    // Re-ensure capture listeners on current globalThis/document in case test harness swapped globals after construction.
    this._attachGlobalCaptureListeners();
    this._focusManager?.activate({ focus: false });

    const prefs = this._currentShortcutPrefs();
    this.modeRadio?.sync?.(prefs.mode);
    this._syncPresetControl(prefs);
    setText(this.noteEl, shortcutsDialogNote(prefs));
    setText(this.footTipEl, this._footerTipText(prefs));
    this.render({ resetSelection: true });
    this.searchInput.focus?.({ preventScroll: true });
  }

  close({ restoreFocus = true } = {}) {
    if (!this.isOpen && !this.dialog?.open) return;
    this.isOpen = false;
    this.capturingActionId = null;
    this.pendingConflict = null;
    this._focusManager?.deactivate({ restoreFocus: false });
    this._detachGlobalCaptureListeners();

    if (typeof this.dialog.close === 'function' && this.dialog.open) {
      try {
        this.dialog.close();
      } catch {
        this.dialog.open = false;
        this.dialog.removeAttribute('open');
      }
    } else {
      this.dialog.open = false;
      this.dialog.removeAttribute('open');
    }

    const prev = this._returnFocus;
    this._returnFocus = null;
    if (restoreFocus) {
      if (prev && prev.isConnected !== false && typeof prev.focus === 'function') {
        prev.focus({ preventScroll: true });
      } else {
        this.studio?.shortcutsButton?.focus?.({ preventScroll: true })
          ?? this.studio?.root?.focus?.({ preventScroll: true });
      }
    }
  }

  toggle() {
    if (this.isOpen) this.close();
    else this.open();
  }

  setQuery(nextQuery) {
    this.query = String(nextQuery ?? '');
    if (this.searchInput.value !== this.query) {
      this.searchInput.value = this.query;
    }
    if (this.clearSearchButton) this.clearSearchButton.hidden = !this.query;
    this.render({ resetSelection: true });
  }

  commands() {
    if (this.scope === 'takeCompare') {
      return buildTakeCompareCommands();
    }
    return buildStudioCommands(this.studio);
  }

  _formatCommandCombos(command, prefs) {
    const resolved = resolvePrefsInput(prefs);
    if (command.action && DEFAULT_KEYMAP[command.action]) {
      return formatActionCombos(command.action, resolved);
    }
    if (!command.characterKey) {
      return {
        combos: Array.isArray(command.shortcuts) ? command.shortcuts : [],
        shortcutDisabled: false,
        unbound: false,
        isCustomized: false,
      };
    }
    const primary = Array.isArray(command.shortcuts?.[0]) ? command.shortcuts[0] : [];
    const formatted = formatShortcutItemKeys(
      {
        keys: primary,
        modifierKeys: command.modifierKeys,
        characterKey: true,
        singleOnly: Boolean(command.singleOnly),
      },
      resolved.mode,
    );
    const combos = [];
    if (!formatted.disabled && formatted.keys?.length) combos.push(formatted.keys);
    if (Array.isArray(command.alwaysShortcuts) && command.alwaysShortcuts.length) {
      combos.push(...command.alwaysShortcuts);
    }
    return {
      combos,
      shortcutDisabled: Boolean(formatted.disabled && combos.length === 0),
      unbound: false,
      isCustomized: false,
    };
  }

  render({ resetSelection = false } = {}) {
    const prefs = this._currentShortcutPrefs();
    const categories = this.scope === 'takeCompare' ? TAKE_COMPARE_CATEGORIES : SHORTCUT_CATEGORIES;
    const all = this.commands().map((cmd) => {
      if (!cmd.action || !DEFAULT_KEYMAP[cmd.action]) return cmd;
      const { combos } = formatActionCombos(cmd.action, prefs);
      return { ...cmd, shortcuts: combos };
    });
    const { items, bestId } = filterStudioCommands(all, this.query);

    const byCategory = new Map(categories.map((cat) => [cat, []]));
    for (const entry of items) {
      const cat = byCategory.has(entry.command.category) ? entry.command.category : categories[categories.length - 1];
      byCategory.get(cat).push(entry);
    }

    const orderedVisible = [];
    this._rowById.clear();
    const sections = [];

    categories.forEach((category, catIdx) => {
      const groupItems = byCategory.get(category) ?? [];
      if (!groupItems.length) return;
      const section = el('section', 'h3c-sc-group h3cx-shortcuts-section');
      section.dataset.category = category;
      const heading = el('h3', 'h3c-sc-group-title h3cx-shortcuts-cat', category);
      heading.id = `h3c-sc-group-${this.scope}-${catIdx}`;
      const list = el('div', 'h3c-sc-list');
      list.setAttribute('role', 'list');
      list.setAttribute('aria-labelledby', heading.id);

      for (const entry of groupItems) {
        const { command, enabled } = entry;
        orderedVisible.push(entry);
        const actionId = command.action && DEFAULT_KEYMAP[command.action] ? command.action : null;
        const actionSpec = actionId ? DEFAULT_KEYMAP[actionId] : null;
        const remappable = Boolean(actionSpec && actionSpec.remappable !== false);
        const isCapturing = Boolean(actionId && this.capturingActionId === actionId);
        const hasConflict = Boolean(actionId && this.pendingConflict?.actionId === actionId);

        const listItem = el(
          'div',
          `h3c-sc-list-item${isCapturing ? ' is-capturing' : ''}${hasConflict ? ' has-conflict' : ''}`,
        );
        listItem.setAttribute('role', 'listitem');

        const { combos, shortcutDisabled, unbound, isCustomized } = this._formatCommandCombos(command, prefs);
        const row = el(
          'div',
          `h3c-sc-item h3cx-shortcuts-row${shortcutDisabled ? ' is-disabled' : ''}${!enabled ? ' is-command-disabled' : ''}`,
        );
        row.id = `h3c-sc-cmd-${command.id}`;
        row.dataset.commandId = command.id;
        row.disabled = !enabled;
        if (actionId) row.dataset.actionId = actionId;
        if (!enabled) row.setAttribute('aria-disabled', 'true');
        const disabledReason = !enabled
          ? (typeof command.disabledReason === 'function' ? command.disabledReason() : (command.disabledReason || ''))
          : '';
        if (disabledReason) row.title = disabledReason;

        const main = el('button', 'h3c-sc-item-main h3cx-shortcuts-desc');
        main.type = 'button';
        main.disabled = !enabled;
        main.append(el('span', 'h3c-sc-item-label', command.label));
        if (command.description) {
          main.append(el('span', 'h3c-sc-item-desc', command.description));
        }
        if (disabledReason) {
          main.append(el('span', 'h3c-sc-item-reason', disabledReason));
        }
        main.addEventListener('click', (event) => {
          event.preventDefault();
          event.stopPropagation();
          if (enabled) this.executeCommandById(command.id);
        });
        row.append(main);

        if (remappable || combos.length > 0 || shortcutDisabled) {
          const controls = el('span', 'h3c-sc-item-controls h3c-sc-keys h3cx-shortcuts-keys');
          if (remappable) {
            const keycapBtn = el(
              'button',
              `h3c-sc-keycap-btn${isCapturing ? ' is-capturing' : ''}${isCustomized ? ' is-customized' : ''}${unbound ? ' is-unbound' : ''}`,
            );
            keycapBtn.type = 'button';
            keycapBtn.dataset.keycapAction = actionId;
            keycapBtn.setAttribute(
              'aria-label',
              isCapturing
                ? `Listening for new shortcut for ${command.label}`
                : `Rebind shortcut for ${command.label}`,
            );
            keycapBtn.title = isCapturing
              ? 'Press a key or chord (Esc to cancel, Backspace to unbind)'
              : 'Click to rebind shortcut';

            if (isCapturing) {
              keycapBtn.append(el('span', 'h3c-sc-capture-prompt', 'Press keys…'));
            } else if (unbound) {
              keycapBtn.append(el('span', 'h3c-sc-off', 'Unbound'));
            } else if (shortcutDisabled) {
              keycapBtn.append(el('span', 'h3c-sc-off', 'Off'));
            } else {
              combos.forEach((combo, cIdx) => {
                if (cIdx > 0) keycapBtn.append(el('span', 'h3c-sc-key-or', '/'));
                const comboSpan = el('span', 'h3cx-shortcuts-combo');
                combo.forEach((part) => {
                  comboSpan.append(el('kbd', 'h3c-sc-kbd', part));
                });
                keycapBtn.append(comboSpan);
              });
            }

            keycapBtn.addEventListener('click', (event) => {
              event.preventDefault();
              event.stopPropagation();
              if (this.capturingActionId === actionId) this.cancelCapture();
              else this.startCapture(actionId);
            });
            controls.append(keycapBtn);

            if (isCustomized) {
              const resetBtn = el('button', 'h3c-sc-reset-btn');
              resetBtn.type = 'button';
              resetBtn.dataset.resetAction = actionId;
              resetBtn.title = `Reset ${command.label} to active preset`;
              resetBtn.setAttribute('aria-label', `Reset shortcut for ${command.label}`);
              resetBtn.append(icon('restore'));
              resetBtn.addEventListener('click', (event) => {
                event.preventDefault();
                event.stopPropagation();
                this._resetAction(actionId);
              });
              controls.append(resetBtn);
            }
          } else if (shortcutDisabled) {
            controls.append(el('span', 'h3c-sc-off', 'Off'));
          } else {
            combos.forEach((combo, cIdx) => {
              if (cIdx > 0) controls.append(el('span', 'h3c-sc-key-or', '/'));
              const comboSpan = el('span', 'h3cx-shortcuts-combo');
              combo.forEach((part) => {
                comboSpan.append(el('kbd', 'h3c-sc-kbd', part));
              });
              controls.append(comboSpan);
            });
          }
          row.append(controls);
        }

        row.addEventListener('mouseenter', () => {
          if (this.activeId !== command.id) {
            this.activeId = command.id;
            this._syncActiveRow();
          }
        });
        row.addEventListener('click', (event) => {
          if (event.target?.closest?.('.h3c-sc-keycap-btn, .h3c-sc-reset-btn, .h3c-sc-conflict')) return;
          event.preventDefault();
          event.stopPropagation();
          if (enabled && typeof command.run === 'function') {
            this.executeCommandById(command.id);
          }
        });

        this._rowById.set(command.id, row);
        listItem.append(row);

        if (hasConflict && this.pendingConflict) {
          const conflict = this.pendingConflict;
          const chordLabel = formatBindingKeys(conflict.binding, 'single').keys.join('+');
          const firstTarget = conflict.conflicts[0];
          const conflictBar = el('div', 'h3c-sc-conflict');
          conflictBar.setAttribute('role', 'alert');
          conflictBar.dataset.conflictAction = actionId;
          const msg = el('span', 'h3c-sc-conflict-msg', `⚠ ${chordLabel} is already assigned to ${firstTarget.label}.`);
          const actions = el('span', 'h3c-sc-conflict-actions');

          const swapBtn = el('button', 'h3c-sc-conflict-btn', 'Swap');
          swapBtn.type = 'button';
          swapBtn.dataset.conflictResolution = 'swap';
          swapBtn.disabled = !firstTarget.remappable;
          swapBtn.addEventListener('click', (event) => {
            event.preventDefault();
            event.stopPropagation();
            this.resolveConflict('swap');
          });

          const reassignBtn = el('button', 'h3c-sc-conflict-btn is-primary', 'Reassign');
          reassignBtn.type = 'button';
          reassignBtn.dataset.conflictResolution = 'reassign';
          reassignBtn.disabled = !firstTarget.remappable;
          reassignBtn.addEventListener('click', (event) => {
            event.preventDefault();
            event.stopPropagation();
            this.resolveConflict('reassign');
          });

          const cancelBtn = el('button', 'h3c-sc-conflict-btn', 'Cancel');
          cancelBtn.type = 'button';
          cancelBtn.dataset.conflictResolution = 'cancel';
          cancelBtn.addEventListener('click', (event) => {
            event.preventDefault();
            event.stopPropagation();
            this.resolveConflict('cancel');
          });

          actions.append(swapBtn, reassignBtn, cancelBtn);
          conflictBar.append(msg, actions);
          listItem.append(conflictBar);
        }

        list.append(listItem);
      }

      section.append(heading, list);
      sections.push(section);
    });

    this._visibleItems = orderedVisible;
    this.gridEl.classList.toggle('is-filtered', Boolean(this.query.trim()) || this.scope === 'takeCompare');

    if (!orderedVisible.length) {
      this.activeId = null;
      const empty = el('p', 'h3c-sc-empty', `No matching commands or shortcuts for "${this.query.trim()}".`);
      this.gridEl.replaceChildren(empty);
      return;
    }

    const stillVisible = !resetSelection && this.activeId && orderedVisible.some((e) => e.command.id === this.activeId);
    if (!stillVisible) {
      this.activeId = bestId ?? orderedVisible[0].command.id;
    }

    this.gridEl.replaceChildren(...sections);
    this._syncActiveRow();
  }

  _syncActiveRow({ scroll = false } = {}) {
    for (const [id, row] of this._rowById.entries()) {
      const active = id === this.activeId;
      row.classList.toggle('is-active', active);
      if (active && scroll) row.scrollIntoView?.({ block: 'nearest' });
    }
  }

  moveSelection(delta) {
    const items = this._visibleItems;
    if (!items.length) return;
    const enabledItems = items.filter((e) => e.enabled);
    const pool = enabledItems.length ? enabledItems : items;
    const curIdx = pool.findIndex((e) => e.command.id === this.activeId);
    const nextIdx = curIdx < 0
      ? (delta >= 0 ? 0 : pool.length - 1)
      : (curIdx + delta + pool.length) % pool.length;
    this.activeId = pool[nextIdx].command.id;
    this._syncActiveRow({ scroll: true });
  }

  executeCommandById(commandId) {
    const entry = this._visibleItems.find((e) => e.command.id === commandId)
      ?? this.commands().map((c) => ({
        command: c,
        enabled: typeof c.isEnabled === 'function' ? Boolean(c.isEnabled()) : true,
      })).find((e) => e.command.id === commandId);
    if (!entry || !entry.enabled || typeof entry.command.run !== 'function') return false;
    this.close({ restoreFocus: true });
    entry.command.run?.(this.studio);
    return true;
  }

  executeActive() {
    if (!this.activeId) return false;
    return this.executeCommandById(this.activeId);
  }

  _handleKeyDown(event) {
    if (!this.isOpen || !event) return;
    if (typeof event === 'object') {
      if (this._seenEvents.has(event)) return;
      this._seenEvents.add(event);
    }

    const key = String(event.key ?? '');
    const code = String(event.code ?? '');

    // Allow Tab / Shift+Tab to reach createModalFocusManager cleanly (even during key capture)!
    if (key === 'Tab') return;

    // Inline key-capture mode: Esc cancels capture without closing modal; Backspace unbinds; other keys bind.
    if (this.capturingActionId) {
      event.stopImmediatePropagation?.();
      event.stopPropagation?.();
      if (key === 'Escape') {
        event.preventDefault?.();
        this.cancelCapture();
        return;
      }
      if (key === 'Backspace' && !event.ctrlKey && !event.metaKey && !event.altKey && !event.shiftKey) {
        event.preventDefault?.();
        const actionId = this.capturingActionId;
        const action = DEFAULT_KEYMAP[actionId];
        this.capturingActionId = null;
        this.pendingConflict = null;
        this._saveOverride(actionId, null, `${action?.label ?? actionId} unbound.`);
        return;
      }
      const captured = bindingFromKeyboardEvent(event);
      if (captured) {
        event.preventDefault?.();
        this._applyCapturedBinding(this.capturingActionId, captured);
      }
      return;
    }

    // Allow ArrowLeft/ArrowRight on the shortcut-mode radio group or scope tablist to reach their handlers!
    if ((key === 'ArrowLeft' || key === 'ArrowRight' || key === 'Home' || key === 'End')
      && (this.modeGroup?.contains?.(event.target) || this.scopeTabsEl?.contains?.(event.target))) {
      event.stopPropagation?.();
      return;
    }

    // Allow native keyboard navigation on the preset <select>
    if (event.target === this.presetSelect && key !== 'Escape') {
      event.stopPropagation?.();
      return;
    }

    // Isolate all other keyboard events from leaking to Studio's document-capture or root listeners underneath.
    event.stopImmediatePropagation?.();
    event.stopPropagation?.();

    if (key === 'Escape') {
      event.preventDefault?.();
      if (this.pendingConflict) {
        this.resolveConflict('cancel');
        return;
      }
      this.close();
      return;
    }

    const prefs = this._currentShortcutPrefs();
    if (matchesActionShortcut(event, 'commandPalette', prefs, 'studio')) {
      event.preventDefault?.();
      this.close();
      return;
    }

    if (event.target !== this.searchInput && matchesActionShortcut(event, 'help', prefs, 'studio')) {
      event.preventDefault?.();
      this.close();
      return;
    }

    if (key === 'ArrowDown') {
      if (event.target === this.bodyEl) return;
      event.preventDefault?.();
      this.moveSelection(1);
      return;
    }

    if (key === 'ArrowUp') {
      if (event.target === this.bodyEl) return;
      event.preventDefault?.();
      this.moveSelection(-1);
      return;
    }

    if (key === 'Enter' && !event.isComposing
      && (event.target === this.searchInput || event.target === this.dialog || event.target === this.bodyEl)) {
      event.preventDefault?.();
      this.executeActive();
    }
  }
}

export function setTriggerLabel(buttonNode, label = '?') {
  if (buttonNode) setText(buttonNode, label);
}
