// Minimal Projects-only Library Manager modal (<dialog class="h3cl-dialog">).
// Talks to /h3c/library/* via an injected host adapter so both `main` and RC share one UI.
import {icon} from './h3c_icons.mjs?v=e91c97b6efd3';
import {ensureFocusStyle} from './h3c_dom.mjs?v=59dbfd6fe908';
import {ensureThemeStyle} from './h3c_theme.mjs?v=4c27dec7b1ef';
import {bindMenuPopover, bindTablist, createLiveAnnouncer} from './h3c_a11y.mjs?v=07682f0adb7b';
import {createModalFocusManager, openAccessibleModalDialog} from './h3c_focus_trap.mjs?v=b350e23a78be';
import {DatasetExportDialog} from './h3c_dataset_export_dialog.mjs?v=07ba928a6b71';
import {formatUserError} from './h3c_copy.mjs?v=9c6375399648';
import {createAsyncLock, runAsyncAction} from './h3c_async.mjs?v=436057b1a295';
import {
  CAST_ASSET_KINDS,
  castAssetMediaUrl,
  deleteCastAsset,
  fetchCastAssets,
  formatCastAssetMediaSummary,
  formatTagsInput,
  parseTagsInput,
  updateCastAsset,
} from './h3c_cast_library.mjs?v=3a780bfeb970';

let nextLibraryId = 0;

const STYLE_ID = 'h3cl-style';
const MOBILE_QUERY = '(max-width:600px)';

const VIEWS = [
  ['active', 'Active'],
  ['pinned', 'Pinned'],
  ['archived', 'Archived'],
  ['trash', 'Trash'],
  ['duplicates', 'Duplicates', true],
  ['empty', 'Empty', true],
];

const SORTS = [
  ['updated', 'desc', 'Updated'],
  ['title', 'asc', 'Name'],
  ['clips', 'desc', 'Clips'],
  ['size', 'desc', 'Size'],
];

const CSS = `
.h3cl-dialog:not([open]) { display: none; }
.h3cl-dialog[open] {
  position: fixed; inset: 0; margin: auto; padding: 0;
  width: min(780px, calc(100vw - 32px)); max-width: calc(100vw - 32px);
  height: min(680px, 82dvh); max-height: 82dvh;
  display: flex; flex-direction: column; overflow: hidden;
  background: var(--h3c-surface, #1d2027); color: var(--h3c-text, #dfe3ea);
  border: 1px solid var(--h3c-border-strong, #414754); border-radius: var(--h3c-dialog-radius, 12px);
  font: 14px/1.45 system-ui, sans-serif;
  box-shadow: var(--h3c-dialog-shadow, 0 20px 60px rgba(0, 0, 0, 0.6));
  z-index: 1600;
}
.h3cl-dialog::backdrop {
  background: var(--h3c-backdrop, rgba(10, 14, 21, 0.75));
  backdrop-filter: var(--h3c-backdrop-blur, blur(2px));
}
.h3cl-dialog * { box-sizing: border-box; }
.h3cl-dialog [hidden] { display: none !important; }

.h3cl-head {
  flex: 0 0 auto; display: flex; align-items: center; gap: 8px;
  padding: 12px 14px; background: var(--h3c-surface, #1d2027); border-bottom: 1px solid var(--h3c-border-strong, #414754);
}
.h3cl-search-wrap {
  position: relative; flex: 1 1 auto; min-width: 0; display: flex; align-items: center;
}
.h3cl-search-icon {
  position: absolute; left: 10px; pointer-events: none; color: var(--h3b-muted, #aab1bd);
  display: inline-flex; align-items: center;
}
.h3cl-search-icon svg { width: 15px; height: 15px; }
.h3cl-search {
  width: 100%; min-width: 0; min-height: 34px; padding: 6px 10px 6px 32px;
  background: var(--h3c-surface-recessed, #12151b); color: var(--h3c-text, #dfe3ea); border: 1px solid var(--h3c-border-strong, #414754); border-radius: var(--h3c-control-radius, 6px);
  font: inherit;
}
.h3cl-search:focus { border-color: var(--h3b-accent, #3d6bb8); }

.h3cl-btn {
  display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  min-height: 30px; padding: 4px 10px; border-radius: var(--h3c-control-radius, 6px);
  border: 1px solid var(--h3b-line, #3a414d); background: var(--h3b-bg, #252a33); color: var(--h3b-text, #dfe3ea);
  font: 500 13px/1.25 system-ui, sans-serif; cursor: pointer; white-space: nowrap;
}
.h3cl-btn:hover:not(:disabled) { background: var(--h3b-hover, #2e343f); border-color: var(--h3b-hover-line, #4b5363); }
.h3cl-btn:focus-visible { outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color, #8fbcff); outline-offset: var(--h3c-focus-offset, 1px); }
.h3cl-btn:disabled { opacity: 0.45; cursor: default; }
.h3cl-btn svg { width: 15px; height: 15px; flex: 0 0 15px; }
.h3cl-btn-primary { background: var(--h3b-accent, #3d6bb8); border-color: var(--h3b-accent-line, #5283d6); color: #fff; }
.h3cl-btn-primary:hover:not(:disabled) { background: var(--h3b-accent-hover, #335ea6); border-color: var(--h3b-accent-hover-line, #6b97e0); }
.h3cl-btn-quiet { background: transparent; border-color: transparent; color: var(--h3b-muted, #aab1bd); padding: 4px 8px; }
.h3cl-btn-quiet:hover:not(:disabled) { background: var(--h3b-hover, #2e343f); color: var(--h3c-text-strong, #f0f3f8); border-color: transparent; }
.h3cl-btn-danger { background: #b83b3b; border-color: #c94c4c; color: #fff; }
.h3cl-btn-danger:hover:not(:disabled) { background: #a33232; border-color: #b84242; }
.h3cl-btn-danger-quiet { background: transparent; border-color: transparent; color: #e28b8b; padding: 4px 8px; }
.h3cl-btn-danger-quiet:hover:not(:disabled) { background: rgba(201, 84, 84, 0.16); color: #ffb3b3; }

.h3cl-filters {
  flex: 0 0 auto; display: flex; flex-direction: column; gap: 8px;
  padding: 8px 14px; background: #1a1c22; border-bottom: 1px solid #2c313c;
}
.h3cl-views-row {
  display: flex; align-items: center; justify-content: space-between; gap: 8px; min-width: 0;
}
.h3cl-mode-bar {
  display: flex; align-items: center; gap: 6px; padding-bottom: 6px; border-bottom: 1px solid var(--h3c-border-subtle, #262b36);
}
.h3cl-mode-btn {
  display: inline-flex; align-items: center; gap: 6px; min-height: 28px; padding: 3px 11px;
  border-radius: var(--h3c-control-radius, 6px); border: 1px solid transparent; background: transparent; color: var(--h3b-muted, #aab1bd);
  font: 600 12px/1.2 system-ui, sans-serif; cursor: pointer; white-space: nowrap;
}
.h3cl-mode-btn:hover { background: var(--h3c-surface-hover, #252a33); color: var(--h3c-text, #dfe3ea); }
.h3cl-mode-btn[aria-pressed="true"] { background: var(--h3c-surface-hover, #252a33); border-color: var(--h3c-state-active-border, #5b84c9); color: var(--h3c-text-strong, #f0f3f8); }
.h3cl-mode-btn:focus-visible { outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color, #8fbcff); outline-offset: var(--h3c-focus-offset-inset, -2px); }
.h3cl-cast-filters { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; }
.h3cl-cast-row {
  display: flex; flex-direction: column; gap: 8px; padding: 10px 14px; border-bottom: 1px solid var(--h3c-border, #2c313c);
}
.h3cl-cast-row:hover { background: var(--h3c-surface, #1d2027); }
.h3cl-cast-row-top { display: flex; align-items: flex-start; gap: 10px; min-width: 0; }
.h3cl-cast-thumb, .h3cl-cast-mark {
  flex: 0 0 44px; width: 44px; height: 44px; border-radius: var(--h3c-control-radius, 6px);
}
.h3cl-cast-thumb { object-fit: cover; background: var(--h3c-surface-recessed, #12151b); border: 1px solid var(--h3c-border-strong, #414754); }
.h3cl-cast-mark {
  display: inline-flex; align-items: center; justify-content: center;
  background: var(--h3c-surface-elevated, #222630); border: 1px solid var(--h3c-border-strong, #414754); color: var(--h3b-muted, #aab1bd); font-size: 16px;
}
.h3cl-cast-main { flex: 1 1 auto; min-width: 0; display: flex; flex-direction: column; gap: 3px; }
.h3cl-cast-title-line { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.h3cl-cast-name { font-weight: 600; color: var(--h3c-text-strong, #f0f3f8); }
.h3cl-cast-kind {
  font-size: 11px; padding: 1px 6px; border-radius: 999px; border: 1px solid var(--h3c-border-control, #6b768c);
  color: var(--h3b-muted, #aab1bd); text-transform: capitalize;
}
.h3cl-cast-meta { font-size: 12px; color: var(--h3b-muted, #aab1bd); }
.h3cl-cast-desc { font-size: 12px; color: var(--h3c-text, #dfe3ea); line-height: 1.4; }
.h3cl-cast-tags { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 2px; }
.h3cl-cast-tag {
  font-size: 11px; padding: 1px 6px; border-radius: 4px; background: var(--h3c-surface-hover, #252a33); color: var(--h3c-text, #dfe3ea);
}
.h3cl-cast-actions { flex: 0 0 auto; display: inline-flex; align-items: center; gap: 4px; flex-wrap: wrap; }
.h3cl-cast-editor {
  display: flex; flex-direction: column; gap: 8px; padding: 10px; border-radius: var(--h3c-control-radius, 6px);
  background: var(--h3c-surface-recessed, #12151b); border: 1px solid var(--h3c-state-active-border, #5b84c9);
}
.h3cl-cast-editor-grid { display: grid; grid-template-columns: minmax(0, 1fr) 140px; gap: 8px; }
.h3cl-cast-field { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.h3cl-cast-field label { font-size: 11px; color: var(--h3b-muted, #aab1bd); }
.h3cl-cast-input, .h3cl-cast-textarea {
  width: 100%; min-width: 0; padding: 5px 8px; border-radius: 5px;
  border: 1px solid var(--h3c-border-control, #6b768c); background: var(--h3c-surface-low, #181c23); color: var(--h3c-text, #dfe3ea); font: 13px/1.35 system-ui, sans-serif;
}
.h3cl-cast-input:focus, .h3cl-cast-textarea:focus { outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color, #8fbcff); outline-offset: 0; }
.h3cl-views {
  display: flex; align-items: center; gap: 4px; overflow-x: auto; min-width: 0;
  scrollbar-width: thin;
}
.h3cl-pill {
  display: inline-flex; align-items: center; gap: 5px;
  min-height: 28px; padding: 3px 10px; border-radius: 5px;
  border: 1px solid transparent; background: transparent; color: #aab1bd;
  font: 500 12px/1.2 system-ui, sans-serif; cursor: pointer; white-space: nowrap;
}
.h3cl-pill:hover { background: #252a33; color: #dfe3ea; }
.h3cl-pill:focus-visible { outline: 2px solid #8fbcff; outline-offset: -2px; }
.h3cl-pill[aria-selected="true"],
.h3cl-pill[aria-pressed="true"] { background: var(--h3c-surface-hover, #252a33); border-color: var(--h3c-state-active-border, #5b84c9); color: var(--h3c-text, #dfe3ea); }
.h3cl-pill-count { font-variant-numeric: tabular-nums; color: var(--h3b-muted, #aab1bd); }
.h3cl-pill[aria-selected="true"] .h3cl-pill-count,
.h3cl-pill[aria-pressed="true"] .h3cl-pill-count { color: var(--h3c-text, #dfe3ea); }

.h3cl-controls {
  display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
}
.h3cl-control-group { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; min-width: 0; }
.h3cl-select {
  min-height: 28px; padding: 3px 8px; border-radius: var(--h3c-control-radius, 6px);
  border: 1px solid var(--h3c-border-strong, #414754); background: var(--h3c-surface-recessed, #12151b); color: var(--h3c-text, #dfe3ea);
  font: 12px/1.3 system-ui, sans-serif; max-width: 220px; color-scheme: dark;
}
.h3cl-select:focus { outline: var(--h3c-focus-width, 2px) solid var(--h3b-accent, #3d6bb8); outline-offset: 0; }
.h3cl-control-label { font-size: 12px; color: #aab1bd; }

.h3cl-banner {
  flex: 0 0 auto; display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  padding: 8px 14px; font-size: 12px; border-bottom: 1px solid #2c313c; background: #1a1c22; color: #aab1bd;
}
.h3cl-banner-error { background: rgba(201, 84, 84, 0.14); color: #f2b4b4; border-bottom-color: rgba(201, 84, 84, 0.35); }
.h3cl-banner-confirm { background: #221b1e; color: #dfe3ea; border-bottom-color: rgba(201, 84, 84, 0.45); }
.h3cl-banner-folder { background: #1a1c22; color: #dfe3ea; }
.h3cl-banner-actions { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.h3cl-folder-input {
  flex: 1 1 180px; min-width: 140px; min-height: 28px; padding: 4px 8px;
  background: #15171c; color: #dfe3ea; border: 1px solid #3d6bb8; border-radius: 5px;
  font: 13px/1.3 system-ui, sans-serif;
}
.h3cl-delete-media {
  display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: #dfe3ea; cursor: pointer;
}

.h3cl-panel {
  flex: 1 1 auto; min-height: 0; display: flex; flex-direction: column;
}
.h3cl-list {
  flex: 1 1 auto; min-height: 0; overflow-y: auto; background: #15171c;
  padding: 0; margin: 0; list-style: none;
}
.h3cl-empty {
  padding: 36px 20px; text-align: center; color: #aab1bd; font-size: 13px;
}
.h3cl-empty-error {
  display: flex; flex-direction: column; align-items: center; gap: 10px;
  color: #f2b4b4;
}

.h3cl-folder-group {
  border-bottom: 1px solid #2c313c;
  background: #15171c;
}
.h3cl-folder-summary {
  display: flex; align-items: center; gap: 8px;
  padding: 6px 14px;
  background: #1a1c22; color: #dfe3ea;
  user-select: none;
  transition: background-color 0.1s;
}
.h3cl-folder-summary:hover { background: #222630; }
.h3cl-folder-toggle {
  flex: 1 1 auto; min-width: 0; min-height: 28px;
  display: flex; align-items: center; gap: 8px;
  padding: 4px 0; border: 0; border-radius: 4px;
  background: transparent; color: inherit; font: inherit; text-align: left;
  cursor: pointer;
}
.h3cl-folder-toggle:focus-visible { outline: 2px solid #8fbcff; outline-offset: 2px; }
.h3cl-folder-chevron {
  flex: 0 0 auto; display: inline-flex; align-items: center; justify-content: center;
  width: 16px; height: 16px; color: #aab1bd;
  rotate: -90deg;
}
.h3cl-folder-summary:dir(rtl) .h3cl-folder-chevron { rotate: 90deg; }
.h3cl-folder-group[data-expanded="true"] > .h3cl-folder-summary .h3cl-folder-chevron { rotate: 0deg; }
@media (prefers-reduced-motion: no-preference) {
  .h3cl-folder-chevron { transition: rotate 0.18s ease; }
}
.h3cl-folder-chevron svg { width: 14px; height: 14px; }
.h3cl-folder-icon {
  flex: 0 0 auto; display: inline-flex; align-items: center; color: #aab1bd;
}
.h3cl-folder-icon svg { width: 15px; height: 15px; }
.h3cl-folder-name {
  font-size: 14px; font-weight: 600; color: #dfe3ea;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0;
}
.h3cl-folder-count {
  flex: 0 0 auto; font-size: 12px; color: #aab1bd; font-variant-numeric: tabular-nums;
}
.h3cl-folder-actions {
  margin-left: auto; flex: 0 0 auto; display: inline-flex; align-items: center; gap: 4px;
}
.h3cl-folder-actions .h3cl-btn { min-height: 26px; padding: 2px 7px; font-size: 12px; }
.h3cl-folder-body {
  background: #15171c;
  border-top: 1px solid #262b35;
}
.h3cl-folder-body .h3cl-row { padding-left: 28px; }
.h3cl-folder-body .h3cl-row:last-child { border-bottom: 0; }
.h3cl-folder-loading, .h3cl-folder-empty {
  padding: 14px 28px; font-size: 12px; color: #aab1bd;
}
.h3cl-delete-folder-copy {
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
}

.h3cl-row {
  display: flex; align-items: center; gap: 8px;
  padding: 9px 14px; border-bottom: 1px solid #2c313c;
  background: transparent; transition: background-color 0.1s;
}
.h3cl-row:hover, .h3cl-row[data-focused="true"] { background: #252a33; }
.h3cl-row[data-focused="true"] { transition: none; }
.h3cl-row[data-current="true"] { box-shadow: inset 3px 0 0 #3d6bb8; }

.h3cl-check {
  flex: 0 0 auto; width: 15px; height: 15px; margin: 0; accent-color: var(--h3b-accent); cursor: pointer;
}
.h3cl-pin {
  flex: 0 0 auto; display: inline-flex; align-items: center; justify-content: center;
  width: 26px; height: 26px; padding: 0; border: 0; border-radius: 4px;
  background: transparent; color: var(--h3c-icon-muted, #8892a4); cursor: pointer;
}
.h3cl-pin:hover { background: rgba(255, 255, 255, 0.06); color: #dfe3ea; }
.h3cl-pin[aria-pressed="true"] { color: #e2b857; }
.h3cl-pin[aria-pressed="true"] svg { fill: currentColor; }
.h3cl-pin svg { width: 15px; height: 15px; }

.h3cl-main {
  flex: 1 1 auto; min-width: 0; display: flex; flex-direction: column; gap: 2px;
  cursor: pointer; padding: 2px 0;
}
button.h3cl-main {
  width: 100%; border: 0; border-radius: 4px; background: transparent;
  color: inherit; font: inherit; text-align: left;
}
button.h3cl-main:focus-visible { outline: 2px solid #8fbcff; outline-offset: 2px; }
.h3cl-main[aria-disabled="true"] { cursor: default; }
.h3cl-title-line {
  display: flex; align-items: center; gap: 6px; min-width: 0;
}
.h3cl-title {
  font-size: 14px; font-weight: 500; color: #dfe3ea;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0;
}
.h3cl-rename-wrap {
  display: flex; align-items: center; gap: 4px; flex: 1 1 auto; min-width: 0;
}
.h3cl-rename-input {
  flex: 1 1 auto; min-width: 120px; min-height: 26px; padding: 2px 7px;
  background: #15171c; color: #dfe3ea; border: 1px solid #3d6bb8; border-radius: 4px;
  font: 500 14px/1.3 system-ui, sans-serif;
}
.h3cl-current {
  flex: 0 0 auto; padding: 1px 6px; border-radius: 4px;
  background: rgba(61, 107, 184, 0.24); border: 1px solid rgba(61, 107, 184, 0.65);
  color: #cfe0ff; font-size: 11px; font-weight: 500; line-height: 1.4;
}
.h3cl-tag {
  flex: 0 0 auto; padding: 1px 6px; border-radius: 4px;
  background: rgba(255, 255, 255, 0.06); color: #aab1bd;
  font-size: 11px; line-height: 1.4;
}
.h3cl-tag-dup { background: rgba(226, 184, 87, 0.14); color: #e2c078; }

.h3cl-sub {
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  font-size: 12px; color: #aab1bd; font-variant-numeric: tabular-nums;
}
.h3cl-folder-pill {
  display: inline-flex; align-items: center; gap: 4px;
  padding: 0 6px; border-radius: 4px; background: #1d2027; border: 1px solid #2c313c;
  color: #c5ccd8; font-size: 11px; line-height: 18px;
}
.h3cl-folder-pill svg { width: 11px; height: 11px; }

.h3cl-stats {
  flex: 0 0 auto; display: flex; flex-direction: column; align-items: flex-end; gap: 1px;
  font-size: 12px; color: #aab1bd; font-variant-numeric: tabular-nums; white-space: nowrap;
}
.h3cl-stats-meta { display: inline-flex; align-items: center; gap: 6px; }
.h3cl-size { color: #c7ceda; }
.h3cl-storage-total {
  font-size: 12px; color: #aab1bd; font-variant-numeric: tabular-nums; white-space: nowrap;
  padding: 2px 7px; border-radius: 5px; background: #20242c; border: 1px solid #2c313c;
}
.h3cl-clips { color: #c7ceda; }

.h3cl-actions {
  flex: 0 0 auto; display: flex; align-items: center; gap: 2px;
}
.h3cl-actions .h3cl-btn-quiet {
  color: var(--h3c-action-muted, #939cab);
  transition: color 0.1s;
}
.h3cl-row:hover .h3cl-actions .h3cl-btn-quiet,
.h3cl-row:focus-within .h3cl-actions .h3cl-btn-quiet,
.h3cl-row[data-focused="true"] .h3cl-actions .h3cl-btn-quiet,
.h3cl-row[data-menu-open="true"] .h3cl-actions .h3cl-btn-quiet { color: #dfe3ea; }
.h3cl-row[data-focused="true"] .h3cl-actions .h3cl-btn-quiet { transition: none; }
.h3cl-actions .h3cl-btn { min-height: 26px; padding: 2px 7px; font-size: 12px; }
.h3cl-menu {
  display: inline-flex; align-items: center; gap: 2px;
  padding: 2px; border-radius: 5px; background: #1d2027; border: 1px solid #2c313c;
}
.h3cl-move-select { max-width: 140px; min-height: 26px; }

.h3cl-bulk {
  flex: 0 0 auto; display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
  padding: 10px 14px; background: #1d2027; border-top: 1px solid #2c313c;
}
.h3cl-bulk-count { font-size: 13px; font-weight: 500; color: #dfe3ea; font-variant-numeric: tabular-nums; }
.h3cl-bulk-actions { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }

@media ${MOBILE_QUERY} {
  .h3cl-dialog[open] {
    width: 100vw; height: 100dvh; max-width: none; max-height: none;
    margin: 0; border-radius: 0; border: 0;
  }
  .h3cl-search, .h3cl-rename-input, .h3cl-folder-input, .h3cl-select { font-size: 16px; min-height: 44px; }
  .h3cl-btn, .h3cl-pill, .h3cl-pin { min-height: 44px; }
  .h3cl-folder-actions .h3cl-btn, .h3cl-actions .h3cl-btn { min-height: 44px; padding: 8px 10px; }
  .h3cl-pin { width: 44px; height: 44px; }
  .h3cl-row { flex-wrap: wrap; padding: 10px 12px; min-height: 52px; }
  .h3cl-actions { width: 100%; justify-content: flex-end; }
  .h3cl-folder-summary { min-height: 44px; padding: 6px 12px; flex-wrap: wrap; }
  .h3cl-folder-toggle { min-height: 44px; }
  .h3cl-folder-body .h3cl-row { padding-left: 16px; }
}
`;

function ensureStyle() {
  ensureFocusStyle();
  ensureThemeStyle();
  if (document.getElementById(STYLE_ID)) return;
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

function makeButton(label, className, onClick, {title, ariaLabel, iconName} = {}) {
  const btn = el('button', className);
  btn.type = 'button';
  if (iconName) btn.append(icon(iconName));
  if (label) btn.append(el('span', null, label));
  if (title) btn.title = title;
  if (ariaLabel) btn.setAttribute('aria-label', ariaLabel);
  btn.addEventListener('click', (event) => {
    event.preventDefault();
    event.stopPropagation();
    onClick(event);
  });
  return btn;
}

function displayTitleOf(project) {
  return project.display_title || project.title || project.sequence || project.id;
}

export function formatDiskBytes(bytes) {
  if (!Number.isFinite(bytes) || bytes < 0) return '';
  if (bytes === 0) return '0 B';
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  if (bytes < 1024 ** 2) return `${Math.round(bytes / 1024)} KB`;
  if (bytes < 1024 ** 3) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
}

export function formatRelativeTime(ts, now = Date.now()) {
  if (!Number.isFinite(ts) || ts <= 0) return '';
  const tsMs = ts < 1e12 ? ts * 1000 : ts;
  const nowMs = now < 1e12 ? now * 1000 : now;
  const diff = Math.max(0, Math.floor((nowMs - tsMs) / 1000));
  if (diff < 60) return 'just now';
  if (diff < 3600) return `${Math.floor(diff / 60)}m`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h`;
  if (diff < 7 * 86400) return `${Math.floor(diff / 86400)}d`;
  if (diff < 30 * 86400) return `${Math.floor(diff / (7 * 86400))}w`;
  if (diff < 365 * 86400) return `${Math.floor(diff / (30 * 86400))}mo`;
  return `${Math.floor(diff / (365 * 86400))}y`;
}

export function selectDuplicateExtras(projects) {
  const groups = new Map();
  for (const project of projects ?? []) {
    if (!project?.duplicate_group) continue;
    if (!groups.has(project.duplicate_group)) groups.set(project.duplicate_group, []);
    groups.get(project.duplicate_group).push(project);
  }
  const extras = [];
  for (const members of groups.values()) {
    if (members.length < 2) continue;
    const sorted = [...members].sort((a, b) =>
      (b.updated ?? 0) - (a.updated ?? 0)
      || (b.rendered ?? 0) - (a.rendered ?? 0)
      || (b.created ?? 0) - (a.created ?? 0)
      || String(a.id).localeCompare(String(b.id)));
    for (const extra of sorted.slice(1)) extras.push(extra.id);
  }
  return extras;
}

export class LibraryManager {
  constructor(adapter) {
    ensureStyle();
    this.adapter = adapter;
    this.mount = adapter.mount ?? document.body ?? null;
    this.searchDebounceMs = adapter.searchDebounceMs ?? 160;
    this.query = '';
    this.mode = 'projects'; // 'projects' | 'cast'
    this.castKind = '';
    this.castAssets = [];
    this.castCounts = {all: 0, character: 0, place: 0, prop: 0};
    this.editingCastAssetId = null;
    this.view = 'active';
    this.folder = '';
    this.expandedFolder = null;
    this.defaultFolder = 'General';
    this.folderLoading = null;
    this.sort = 'updated';
    this.dir = 'desc';
    this.projects = [];
    this.folders = [];
    this.totalDiskBytes = null;
    this._totalDiskSeq = 0;
    this._totalDiskInFlight = false;
    this.counts = {active: 0, pinned: 0, archived: 0, trash: 0, duplicates: 0, empty: 0, all: 0};
    this.selected = new Set();
    this.focusedIndex = 0;
    this._renderedRows = [];
    this.renamingId = null;
    this.menuOpenId = null;
    this._activeMenuHandle = null;
    this._activeMenuContext = null;
    this._tabCloseTimer = null;
    this._pendingMenuDetach = null;
    this._outsideMenuListener = null;
    this._menuFocusInListener = null;
    this._menuPointerReleaseListener = null;
    this._deferMenuCloseForRowPress = false;
    this._rowPressReleaseTimer = null;
    this.moveOpenId = null;
    this.pendingMoveId = null;
    this.folderEditor = null; // { mode: 'create' | 'rename', oldName?: string, moveProjectId?: string, moveProjectIds?: string[] }
    this.confirmState = null; // { kind: 'delete-projects' | 'delete-folder', projects?: [], folder?: string }
    this.statusMessage = '';
    this.statusIsError = false;
    this._statusIsLoadError = false;
    this.loadError = null;
    this.requestSeq = 0;
    this._sessionSeq = 0;
    this._destroyed = false;
    this.searchTimer = null;
    this.loading = false;
    this._lastFocusedControl = null;
    this._mutationFocusRestoreTarget = null;
    this._dialogFocusInListener = null;
    this.announcer = null;
    this.mutationLock = createAsyncLock();
    this._unsubscribeMutationLock = this.mutationLock.subscribe(() => this._syncMutationControls());
    this.build();
  }

  isFolderFirstMode() {
    return !this.query.trim() && this.view !== 'duplicates';
  }

  folderOptionNames() {
    const names = [];
    const seen = new Set();
    for (const folder of this.folders ?? []) {
      const clean = String(typeof folder === 'string' ? folder : folder?.name ?? '').trim();
      if (!clean || seen.has(clean)) continue;
      seen.add(clean);
      names.push(clean);
    }
    if (!seen.has(this.defaultFolder)) names.unshift(this.defaultFolder);
    return names;
  }

  get isOpen() {
    return Boolean(this.dialog?.open);
  }

  canOpen() {
    return this.adapter.canOpen ? Boolean(this.adapter.canOpen()) : true;
  }

  openDisabledReason() {
    return this.adapter.openDisabledReason?.() ?? 'Open from a workflow with an H3C_Story node';
  }

  supportsDeleteMediaOption() {
    return Boolean(this.adapter.supportsDeleteMediaOption?.());
  }

  build() {
    const dialog = this.dialog = el('dialog', 'h3cl-dialog');
    dialog.tabIndex = -1;
    dialog.setAttribute('aria-label', 'Project library');
    dialog.addEventListener('keydown', (event) => this.onKeydown(event));
    this._dialogFocusInListener = (event) => {
      const target = event?.target ?? null;
      if (!target || target === this.dialog || target === this.confirmBar) return;
      if (this.dialog?.contains?.(target)) {
        this._lastFocusedControl = target;
      }
    };
    dialog.addEventListener('focusin', this._dialogFocusInListener);

    // Header: search + New project + Close
    const head = el('div', 'h3cl-head');
    const searchWrap = el('div', 'h3cl-search-wrap');
    const searchIcon = el('span', 'h3cl-search-icon');
    searchIcon.append(icon('search'));
    const searchInput = this.searchInput = el('input', 'h3cl-search');
    searchInput.type = 'search';
    searchInput.placeholder = 'Search projects…';
    searchInput.setAttribute('aria-label', 'Search projects');
    searchInput.addEventListener('input', () => {
      this._closeMenu({restoreFocus: false});
      this.clearStatus();
      const prevEmpty = !this.query.trim();
      this.query = searchInput.value;
      const nowEmpty = !this.query.trim();
      if (prevEmpty && !nowEmpty) {
        this.expandedFolder = null;
        this.folderLoading = null;
      } else if (!prevEmpty && nowEmpty) {
        this.expandedFolder = this.folder || null;
        this.folderLoading = null;
        this.projects = [];
      }
      clearTimeout(this.searchTimer);
      this.searchTimer = setTimeout(() => {
        this.searchTimer = null;
        this.refresh();
      }, this.searchDebounceMs);
    });
    searchWrap.append(searchIcon, searchInput);

    this.newProjectButton = makeButton('+ New project', 'h3cl-btn h3cl-btn-primary', () => {
      this.createProject(this.newProjectButton);
    }, {title: 'Start a new blank project'});

    this.closeButton = makeButton('', 'h3cl-btn h3cl-btn-quiet', () => this.close(), {
      title: 'Close project library (Esc)', ariaLabel: 'Close project library', iconName: 'close',
    });
    head.append(searchWrap, this.newProjectButton, this.closeButton);

    // Filter strip: mode switcher (Projects | Cast Assets) + view pills + folder & sort controls
    const filters = el('div', 'h3cl-filters');
    const modeBar = this.modeBarEl = el('div', 'h3cl-mode-bar');
    modeBar.setAttribute('role', 'group');
    modeBar.setAttribute('aria-label', 'Library section');
    this.modeButtons = {};
    for (const [modeKey, modeLabel] of [['projects', 'Projects'], ['cast', 'Cast Assets']]) {
      const mBtn = el('button', 'h3cl-mode-btn', modeLabel);
      mBtn.type = 'button';
      mBtn.dataset.mode = modeKey;
      mBtn.setAttribute('aria-pressed', String(this.mode === modeKey));
      mBtn.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        this.setMode(modeKey);
      });
      this.modeButtons[modeKey] = mBtn;
      modeBar.append(mBtn);
    }

    const castFilters = this.castFiltersEl = el('div', 'h3cl-cast-filters');
    castFilters.setAttribute('role', 'group');
    castFilters.setAttribute('aria-label', 'Filter Cast assets by kind');
    castFilters.hidden = true;
    this.castKindButtons = {};
    for (const [kKey, kLabel] of [['', 'All'], ['character', 'Characters'], ['place', 'Places'], ['prop', 'Props']]) {
      const kBtn = el('button', 'h3cl-pill');
      kBtn.type = 'button';
      kBtn.dataset.castKind = kKey;
      kBtn.setAttribute('aria-pressed', String(this.castKind === kKey));
      kBtn.append(el('span', 'h3cl-pill-label', kLabel), el('span', 'h3cl-pill-count', ''));
      kBtn.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        this.setCastKind(kKey);
      });
      this.castKindButtons[kKey] = kBtn;
      castFilters.append(kBtn);
    }

    const viewsRow = this.viewsRowEl = el('div', 'h3cl-views-row');
    const views = this.viewsEl = el('div', 'h3cl-views');
    this.viewButtons = {};
    const viewEntries = [];
    for (const [key, label, conditional] of VIEWS) {
      const btn = el('button', 'h3cl-pill');
      btn.type = 'button';
      btn.dataset.view = key;
      const labelEl = el('span', 'h3cl-pill-label', label);
      const countEl = el('span', 'h3cl-pill-count', '');
      btn.append(labelEl, countEl);
      if (conditional) btn.hidden = true;
      btn.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        this.setView(key);
      });
      this.viewButtons[key] = btn;
      viewEntries.push({key, tab: btn});
      views.append(btn);
    }

    this.selectExtrasButton = makeButton('Select extras', 'h3cl-btn h3cl-select-extras', () => {
      const extras = selectDuplicateExtras(this.projects);
      for (const id of extras) this.selected.add(id);
      this.renderList();
      this.renderBulkBar();
    }, {title: 'Select all non-newest duplicate copies'});
    this.selectExtrasButton.hidden = true;
    viewsRow.append(views, this.selectExtrasButton);

    const controls = this.controlsEl = el('div', 'h3cl-controls');
    const folderGroup = el('div', 'h3cl-control-group');
    const folderSelect = this.folderSelect = el('select', 'h3cl-select h3cl-folder-select');
    folderSelect.setAttribute('aria-label', 'Filter by folder');
    folderSelect.addEventListener('change', () => {
      this._closeMenu({restoreFocus: false});
      this.clearStatus();
      this.folder = folderSelect.value;
      this.folderEditor = null;
      if (this.isFolderFirstMode()) {
        this.expandedFolder = this.folder || null;
        this.selected.clear();
        this.focusedIndex = 0;
        this.renamingId = null;
        this.moveOpenId = null;
        this.projects = [];
        this.folderLoading = this.expandedFolder;
      }
      this.renderFolderBar();
      this.renderFolderButtons();
      this.renderBulkBar();
      if (this.isFolderFirstMode() && this.folderLoading) this.renderList();
      this.refresh();
    });
    this.addFolderButton = makeButton('+ Folder', 'h3cl-btn h3cl-btn-quiet', () => {
      this.openFolderEditor('create');
    }, {title: 'Create a folder'});
    this.exportFolderButton = makeButton('Export dataset', 'h3cl-btn h3cl-btn-quiet', () => {
      if (this.folder) this.openDatasetExport({mode: 'folder', folder: this.folder});
    }, {title: 'Export all active projects in this folder as one training corpus'});
    this.exportFolderButton.hidden = true;
    this.renameFolderButton = makeButton('Rename folder', 'h3cl-btn h3cl-btn-quiet', () => {
      if (this.folder && this.folder !== this.defaultFolder) this.openFolderEditor('rename', this.folder);
    }, {title: 'Rename the selected folder'});
    this.renameFolderButton.hidden = true;
    this.deleteFolderButton = makeButton('Delete folder', 'h3cl-btn h3cl-btn-danger-quiet', () => {
      if (this.folder && this.folder !== this.defaultFolder) this.openConfirm({kind: 'delete-folder', folder: this.folder});
    }, {title: 'Delete this folder and move its projects to another folder'});
    this.deleteFolderButton.hidden = true;
    folderGroup.append(folderSelect, this.addFolderButton, this.exportFolderButton, this.renameFolderButton, this.deleteFolderButton);

    const sortGroup = el('div', 'h3cl-control-group');
    this.storageTotalEl = el('span', 'h3cl-storage-total');
    this.storageTotalEl.title = 'Total workspace media storage across unique sequences';
    this.storageTotalEl.hidden = true;
    sortGroup.append(this.storageTotalEl, el('span', 'h3cl-control-label', 'Sort'));
    const sortSelect = this.sortSelect = el('select', 'h3cl-select h3cl-sort-select');
    sortSelect.setAttribute('aria-label', 'Sort projects');
    for (const [value, , label] of SORTS) {
      const opt = el('option', null, label);
      opt.value = value;
      sortSelect.append(opt);
    }
    sortSelect.value = this.sort;
    sortSelect.addEventListener('change', () => {
      this._closeMenu({restoreFocus: false});
      this.clearStatus();
      const match = SORTS.find(([key]) => key === sortSelect.value) ?? SORTS[0];
      this.sort = match[0];
      this.dir = match[1];
      this.refresh();
    });
    sortGroup.append(sortSelect);
    controls.append(folderGroup, sortGroup);
    filters.append(modeBar, castFilters, viewsRow, controls);

    // Inline banners (open disabled hint, folder editor, confirm bar, status/error)
    this.hintBanner = el('div', 'h3cl-banner');
    this.hintBanner.hidden = true;

    this.folderBar = el('div', 'h3cl-banner h3cl-banner-folder');
    this.folderBar.hidden = true;

    this.confirmBar = el('div', 'h3cl-banner h3cl-banner-confirm');
    this.confirmBar.tabIndex = -1;
    this.confirmBar.setAttribute('role', 'alertdialog');
    this.confirmBar.setAttribute('aria-label', 'Confirm deletion');
    this.confirmBar.hidden = true;
    this.confirmFocus = createModalFocusManager({
      container: this.confirmBar,
      inertSiblingsOf: this.confirmBar,
      inertExempt: (node) => (
        node === this.announcer?.politeEl
        || node === this.announcer?.assertiveEl
        || Boolean(node?.getAttribute?.('data-h3c-live'))
      ),
      clearAriaModalOnDeactivate: true,
      fallbackFocus: () => this.searchInput ?? this.dialog,
    });

    this.statusBanner = el('div', 'h3cl-banner');
    this.statusBanner.setAttribute('role', 'status');
    this.statusBanner.hidden = true;

    // Project list inside a persistent tabpanel so role="tabpanel" does not collide with listEl's role="listbox"
    this.panelEl = el('div', 'h3cl-panel');
    this.listEl = el('div', 'h3cl-list');
    this.listEl.setAttribute('role', 'listbox');
    this.listEl.setAttribute('aria-label', 'Projects');
    this.panelEl.append(this.listEl);
    this.viewsTablist = bindTablist({
      container: views,
      tabs: viewEntries,
      panel: this.panelEl,
      activeKey: this.view,
      prefix: `h3cl-${++nextLibraryId}`,
      label: 'Project views',
      onSelect: (key) => this.setView(key),
    });

    // Bottom bulk bar
    this.bulkBar = el('div', 'h3cl-bulk');
    this.bulkBar.hidden = true;

    dialog.append(head, filters, this.hintBanner, this.folderBar, this.confirmBar, this.statusBanner, this.panelEl, this.bulkBar);
    this.announcer = createLiveAnnouncer({container: dialog});
  }

  hasSubState() {
    return Boolean(this.renamingId || this.editingCastAssetId || this.confirmState || this.folderEditor || this.menuOpenId || this.moveOpenId);
  }

  _clearRowPressDeferral() {
    this._deferMenuCloseForRowPress = false;
    if (this._rowPressReleaseTimer != null) {
      clearTimeout(this._rowPressReleaseTimer);
      this._rowPressReleaseTimer = null;
    }
  }

  _isFocusInActiveMenu() {
    const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
    const activeMenu = this._activeMenuContext?.menu ?? null;
    return Boolean(activeEl && activeMenu && (activeEl === activeMenu || activeMenu.contains?.(activeEl)));
  }

  _unbindMenuDismissListeners() {
    this._clearRowPressDeferral();
    if (this.dialog) {
      if (this._outsideMenuListener) {
        this.dialog.removeEventListener('pointerdown', this._outsideMenuListener, true);
        this.dialog.removeEventListener('click', this._outsideMenuListener, true);
      }
      if (this._menuFocusInListener) {
        this.dialog.removeEventListener('focusin', this._menuFocusInListener, true);
      }
      if (this._menuPointerReleaseListener) {
        this.dialog.removeEventListener('pointerup', this._menuPointerReleaseListener, true);
        this.dialog.removeEventListener('pointercancel', this._menuPointerReleaseListener, true);
      }
    }
    if (this._menuPointerReleaseListener && typeof document !== 'undefined' && typeof document.removeEventListener === 'function') {
      document.removeEventListener('pointerup', this._menuPointerReleaseListener, true);
      document.removeEventListener('pointercancel', this._menuPointerReleaseListener, true);
    }
    this._outsideMenuListener = null;
    this._menuFocusInListener = null;
    this._menuPointerReleaseListener = null;
  }

  _bindMenuDismissListeners() {
    this._unbindMenuDismissListeners();
    if (!this.dialog) return;

    const normalizeTarget = (raw) => (raw?.nodeType === 3 ? raw.parentNode : raw);
    const isInsideMenuOrTrigger = (ctx, target) => {
      if (!target) return false;
      if (ctx.menu && (target === ctx.menu || ctx.menu.contains?.(target))) return true;
      if (ctx.trigger && (target === ctx.trigger || ctx.trigger.contains?.(target))) return true;
      return false;
    };

    const onOutside = (event) => {
      const ctx = this._activeMenuContext;
      if (!ctx) {
        this._unbindMenuDismissListeners();
        return;
      }
      const target = normalizeTarget(event?.target ?? null);
      if (isInsideMenuOrTrigger(ctx, target)) return;

      if (event?.type === 'pointerdown' && target && ctx.row && (target === ctx.row || ctx.row.contains?.(target))) {
        this._deferMenuCloseForRowPress = true;
        return;
      }

      this._clearRowPressDeferral();
      this._closeMenu({restoreFocus: false, reason: 'outside'});
    };

    const onFocusIn = (event) => {
      const ctx = this._activeMenuContext;
      if (!ctx) {
        this._unbindMenuDismissListeners();
        return;
      }
      if (this._deferMenuCloseForRowPress) return;
      const target = normalizeTarget(event?.target ?? null);
      if (isInsideMenuOrTrigger(ctx, target)) return;
      this._closeMenu({restoreFocus: false, reason: 'focusout'});
    };

    const onPointerRelease = (event) => {
      if (!this._deferMenuCloseForRowPress) return;
      if (event?.type === 'pointercancel') {
        this._clearRowPressDeferral();
        if (this._activeMenuContext) {
          this._closeMenu({restoreFocus: false, reason: 'outside'});
        }
        return;
      }
      if (this._rowPressReleaseTimer != null) return;
      this._rowPressReleaseTimer = setTimeout(() => {
        this._rowPressReleaseTimer = null;
        this._deferMenuCloseForRowPress = false;
        if (this._activeMenuContext) {
          this._closeMenu({restoreFocus: false, reason: 'outside'});
        }
      }, 0);
    };

    this._outsideMenuListener = onOutside;
    this._menuFocusInListener = onFocusIn;
    this._menuPointerReleaseListener = onPointerRelease;
    this.dialog.addEventListener('pointerdown', onOutside, true);
    this.dialog.addEventListener('click', onOutside, true);
    this.dialog.addEventListener('focusin', onFocusIn, true);
    this.dialog.addEventListener('pointerup', onPointerRelease, true);
    this.dialog.addEventListener('pointercancel', onPointerRelease, true);
    if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
      document.addEventListener('pointerup', onPointerRelease, true);
      document.addEventListener('pointercancel', onPointerRelease, true);
    }
  }

  _destroyActiveMenu({restoreFocus = false} = {}) {
    this._unbindMenuDismissListeners();
    if (this._tabCloseTimer != null) {
      clearTimeout(this._tabCloseTimer);
      this._tabCloseTimer = null;
    }
    const pendingDetach = this._pendingMenuDetach;
    this._pendingMenuDetach = null;
    pendingDetach?.();

    const handle = this._activeMenuHandle;
    const ctx = this._activeMenuContext;
    this._activeMenuHandle = null;
    this._activeMenuContext = null;

    if (ctx?.menu) ctx.menu.remove?.();
    if (ctx?.row && this.moveOpenId !== ctx.projectId) {
      delete ctx.row.dataset.menuOpen;
    }
    handle?.destroy?.({restoreFocus});
  }

  _closeMenu({restoreFocus = false, reason = null} = {}) {
    const closedProjectId = this.menuOpenId ?? this._activeMenuContext?.projectId ?? null;
    const ctx = this._activeMenuContext;
    const handle = this._activeMenuHandle;
    this.menuOpenId = null;

    if (reason === 'tab') {
      this._unbindMenuDismissListeners();
      if (this._tabCloseTimer != null) {
        clearTimeout(this._tabCloseTimer);
        this._tabCloseTimer = null;
      }
      const prevPending = this._pendingMenuDetach;
      this._pendingMenuDetach = null;
      prevPending?.();

      this._activeMenuHandle = null;
      this._activeMenuContext = null;
      handle?.destroy?.({restoreFocus: false});

      const detachInPlace = () => {
        this._tabCloseTimer = null;
        this._pendingMenuDetach = null;
        if (ctx?.menu) ctx.menu.remove?.();
        if (ctx?.row && this.moveOpenId !== closedProjectId) {
          delete ctx.row.dataset.menuOpen;
        }
      };
      this._pendingMenuDetach = detachInPlace;
      this._tabCloseTimer = setTimeout(detachInPlace, 0);
      return;
    }

    const triggerConnected = Boolean(
      ctx?.trigger
      && ctx.trigger.isConnected !== false
      && (!this.dialog || this.dialog.contains?.(ctx.trigger)),
    );
    this._destroyActiveMenu({restoreFocus: Boolean(restoreFocus && triggerConnected)});
    if (restoreFocus && !triggerConnected && closedProjectId) {
      this._findMoreButton(closedProjectId)?.focus?.();
    }
  }

  dismissSubState() {
    if (this.editingCastAssetId) {
      if (this.mutationLock.busy) return;
      const closedAssetId = this.editingCastAssetId;
      this.editingCastAssetId = null;
      this.renderList();
      this._findCastEditButton(closedAssetId)?.focus?.();
      return;
    }
    if (this.renamingId) {
      if (this.mutationLock.busy) return;
      this.renamingId = null;
      this.renderList();
      return;
    }
    if (this.confirmState) {
      if (this.mutationLock.busy) return;
      this.confirmState = null;
      this.renderConfirmBar();
      return;
    }
    if (this.folderEditor) {
      if (this.mutationLock.busy) return;
      this.folderEditor = null;
      this.renderFolderBar();
      return;
    }
    if (this.menuOpenId || this.moveOpenId) {
      const hadMenu = Boolean(this.menuOpenId);
      const hadMove = Boolean(this.moveOpenId);
      const closedMenuId = this.menuOpenId;
      const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
      const shouldRestoreFocus = Boolean(
        hadMenu && (
          !activeEl
          || activeEl === this.dialog
          || (typeof document !== 'undefined' && activeEl === document.body)
          || this._isFocusInActiveMenu()
        ),
      );
      this.moveOpenId = null;
      if (hadMenu) {
        this._closeMenu({restoreFocus: shouldRestoreFocus, reason: 'dismiss'});
      }
      if (hadMove) {
        this.renderList();
        if (shouldRestoreFocus && closedMenuId) {
          this._findMoreButton(closedMenuId)?.focus?.();
        }
      }
    }
  }

  async open() {
    if (this._destroyed) return null;
    const sessionSeq = ++this._sessionSeq;
    if (this.mount && !this.dialog.parentNode) this.mount.append(this.dialog);
    const activeFolder = String(this.adapter.currentFolder?.() ?? '').trim();
    this.expandedFolder = this.isFolderFirstMode() && activeFolder ? activeFolder : null;
    this.folder = '';
    this.folderLoading = null;
    this.folders = [];
    this.projects = [];
    this.loadError = null;
    this.renamingId = null;
    this.editingCastAssetId = null;
    this._closeMenu({restoreFocus: false});
    this.moveOpenId = null;
    this.folderEditor = null;
    this.confirmState = null;
    this.selected.clear();
    this.clearStatus();
    this._syncModeChrome();
    this.renderHintBanner();
    this.renderFolderBar();
    this.renderConfirmBar();
    this.renderBulkBar();
    if (!this._dialogController?.isOpen()) {
      this._dialogController = openAccessibleModalDialog(this.dialog, {
        mount: this.mount,
        initialFocus: () => this.searchInput,
        fallbackFocus: () => this.mount,
        beforeCancel: ({reason}) => {
          if (this.confirmState && this.mutationLock.busy) return false;
          if ((reason === 'escape' || reason === 'cancel') && this.hasSubState()) {
            this.dismissSubState();
            return false;
          }
          return true;
        },
        onBeforeClose: () => {
          this._cleanupState();
        },
        onClose: () => {
          this._dialogController = null;
          this.adapter.onOpenChange?.(false);
        },
      });
    } else {
      this.searchInput.focus?.();
    }
    this.adapter.onOpenChange?.(true);
    const refreshPromise = this.refresh();
    const refreshSeq = this.requestSeq;
    const data = await refreshPromise;
    if (
      !this._destroyed
      && sessionSeq === this._sessionSeq
      && refreshSeq === this.requestSeq
      && data
      && !this.loadError
      && this.isFolderFirstMode()
      && this.expandedFolder === null
    ) {
      const showEmptyFolders = this.view === 'active' || this.view === 'all';
      const visibleFolders = (this.folders ?? []).filter((folder) =>
        showEmptyFolders || folder.count == null || folder.count > 0);
      if (visibleFolders.length === 1) {
        const soleFolder = visibleFolders[0];
        const soleName = String(typeof soleFolder === 'string' ? soleFolder : soleFolder?.name ?? '').trim();
        const soleHasProjects = typeof soleFolder === 'string' || soleFolder.count == null || soleFolder.count > 0;
        if (soleName && soleHasProjects) {
          this.expandedFolder = soleName;
          return this.refresh();
        }
      }
    }
    return data;
  }

  _cleanupState() {
    this._sessionSeq += 1;
    this._totalDiskSeq += 1;
    this._totalDiskInFlight = false;
    this.datasetExportDialog?.close?.();
    clearTimeout(this.searchTimer);
    this.searchTimer = null;
    this.renamingId = null;
    this.editingCastAssetId = null;
    this._closeMenu({restoreFocus: false});
    this.moveOpenId = null;
    this.folderEditor = null;
    this.confirmState = null;
    this.confirmFocus?.deactivate({restoreFocus: false});
    this._lastFocusedControl = null;
    this._mutationFocusRestoreTarget = null;
    this.announcer?.clear?.();
  }

  close() {
    this._cleanupState();
    const controller = this._dialogController;
    this._dialogController = null;
    if (controller) {
      controller.close({restoreFocus: true});
    } else if (this.dialog.open) {
      if (typeof this.dialog.close === 'function') this.dialog.close();
      else {
        this.dialog.open = false;
        this.adapter.onOpenChange?.(false);
      }
    }
  }

  destroy() {
    this._destroyed = true;
    this.close();
    this._unsubscribeMutationLock?.();
    this._unsubscribeMutationLock = null;
    if (this._dialogFocusInListener) {
      this.dialog?.removeEventListener?.('focusin', this._dialogFocusInListener);
      this._dialogFocusInListener = null;
    }
    this._lastFocusedControl = null;
    this._mutationFocusRestoreTarget = null;
    this.announcer?.destroy?.();
    this.announcer = null;
    this.dialog.remove();
  }

  _isActiveSession(sessionSeq) {
    return !this._destroyed && this.isOpen && sessionSeq === this._sessionSeq;
  }

  _clearMutationErrorStatus() {
    if (this.statusMessage && !this._statusIsLoadError) {
      this.clearStatus();
    }
  }

  _firstInteractiveListControl() {
    if (!this.listEl) return null;
    const candidates = this.listEl.querySelectorAll?.('.h3cl-main, .h3cl-folder-toggle, button') ?? [];
    for (const node of candidates) {
      if (node && !node.hidden && !node.disabled && node.isConnected !== false) {
        return node;
      }
    }
    return null;
  }

  _restoreFocusAfterRetry(origin) {
    const retryTarget = origin === 'list'
      ? (this.listEl?.querySelector?.('.h3cl-retry-btn') ?? this.statusBanner?.querySelector?.('.h3cl-retry-btn'))
      : (this.statusBanner?.querySelector?.('.h3cl-retry-btn') ?? this.listEl?.querySelector?.('.h3cl-retry-btn'));
    if (retryTarget && !retryTarget.hidden && !retryTarget.disabled) {
      retryTarget.focus?.();
      return;
    }
    const target = this._firstInteractiveListControl() ?? this.searchInput;
    target?.focus?.();
  }

  _collectMutationControls() {
    const controls = new Set();
    for (const control of [
      this.newProjectButton,
      this.addFolderButton,
      this.exportFolderButton,
      this.renameFolderButton,
      this.deleteFolderButton,
    ]) {
      if (control) controls.add(control);
    }
    for (const container of [this.folderBar, this.confirmBar, this.bulkBar]) {
      if (!container) continue;
      for (const control of container.querySelectorAll?.('button, select, input') ?? []) {
        controls.add(control);
      }
    }
    if (this.statusBanner) {
      for (const control of this.statusBanner.querySelectorAll?.('.h3cl-retry-btn') ?? []) {
        controls.add(control);
      }
    }
    if (this.listEl) {
      for (const container of this.listEl.querySelectorAll?.('.h3cl-folder-actions, .h3cl-actions, .h3cl-rename-wrap, .h3cl-cast-actions, .h3cl-cast-editor') ?? []) {
        for (const control of container.querySelectorAll?.('button, select, input, textarea') ?? []) {
          controls.add(control);
        }
      }
      for (const control of this.listEl.querySelectorAll?.('.h3cl-pin, .h3cl-main, .h3cl-retry-btn') ?? []) {
        if (control.tagName === 'BUTTON') controls.add(control);
      }
    }
    return controls;
  }

  _isRestoreTargetVisible(target) {
    for (let node = target; node && node !== this.dialog; node = node.parentNode) {
      if (node.hidden || node.getAttribute?.('hidden') != null) return false;
      if (node.inert || node.getAttribute?.('inert') != null) return false;
    }
    return true;
  }

  _syncMutationControls() {
    const busy = Boolean(this.mutationLock?.busy);
    const controls = this._collectMutationControls();
    const doc = typeof document !== 'undefined' ? document : null;
    const active = doc?.activeElement ?? null;
    const confirmActive = Boolean(this.confirmState && this.confirmBar && !this.confirmBar.hidden);
    const parkTarget = confirmActive ? this.confirmBar : this.dialog;

    if (busy && this.isOpen && doc && parkTarget) {
      if (active && controls.has(active)) {
        this._mutationFocusRestoreTarget = active;
        parkTarget.focus?.();
      } else if (active == null || active === doc.body) {
        const last = this._lastFocusedControl;
        if (last && this.dialog?.contains?.(last) && (controls.has(last) || last.disabled)) {
          if (!this._mutationFocusRestoreTarget) {
            this._mutationFocusRestoreTarget = last;
          }
          parkTarget.focus?.();
        }
      }
    }

    for (const control of controls) {
      control.disabled = busy;
    }

    if (!busy) {
      const restoreTarget = this._mutationFocusRestoreTarget;
      this._mutationFocusRestoreTarget = null;
      if (this.isOpen && doc && restoreTarget) {
        const currentActive = doc.activeElement;
        const isParked = currentActive === this.dialog || currentActive === this.confirmBar;
        const inAllowedScope = confirmActive
          ? Boolean(this.confirmBar?.contains?.(restoreTarget))
          : Boolean(this.dialog?.contains?.(restoreTarget));
        if (
          isParked
          && inAllowedScope
          && restoreTarget.isConnected !== false
          && !restoreTarget.disabled
          && this._isRestoreTargetVisible(restoreTarget)
        ) {
          restoreTarget.focus?.();
        }
      }
    }
  }

  async createProject(button = this.newProjectButton, folderOverride = null) {
    const folder = folderOverride ?? (this.expandedFolder || this.folder || this.defaultFolder);
    const sessionSeq = this._sessionSeq;
    return runAsyncAction({button, busyLabel: button ? 'Creating…' : null, lock: this.mutationLock}, async () => {
      this._clearMutationErrorStatus();
      try {
        await this.adapter.createProject?.({folder});
        if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        this.clearStatus();
        if (this.isOpen) this.close();
      } catch (error) {
        if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        this.showStatus(error, true, {
          onRetry: () => this.createProject(null, folder),
        });
      }
    });
  }

  setView(view) {
    if (this.view === view) return;
    this.view = view;
    this.folder = '';
    this.expandedFolder = null;
    this.folderLoading = null;
    this.folders = [];
    this.projects = [];
    this.loadError = null;
    this.clearStatus();
    this.selected.clear();
    this.focusedIndex = 0;
    this.renamingId = null;
    this._closeMenu({restoreFocus: false});
    this.moveOpenId = null;
    this.confirmState = null;
    this.renderConfirmBar();
    this.renderBulkBar();
    this.renderViews();
    this.renderFolders();
    this.refresh();
  }

  showStatus(message, isError = false, options = null) {
    const onRetry = typeof options === 'function' ? options : (options?.onRetry ?? null);
    const fallback = (options && typeof options === 'object' && options.fallback) || undefined;
    this.statusIsError = Boolean(isError);
    this.statusMessage = message
      ? (this.statusIsError ? formatUserError(message, fallback) : String(message))
      : '';
    this._statusIsLoadError = Boolean(isError && options && typeof options === 'object' && options.isLoadError);
    this.statusBanner.hidden = !this.statusMessage;
    this.statusBanner.classList.toggle('h3cl-banner-error', this.statusIsError);
    this.statusBanner.setAttribute('role', this.statusIsError ? 'alert' : 'status');
    this.statusBanner.replaceChildren();
    if (!this.statusMessage) return;
    const actions = el('div', 'h3cl-banner-actions');
    if (typeof onRetry === 'function') {
      const retryBtn = makeButton('Retry', 'h3cl-btn h3cl-retry-btn', async () => {
        const shouldRestoreFocus = typeof document !== 'undefined' && document.activeElement === retryBtn;
        const sessionSeq = this._sessionSeq;
        await runAsyncAction({button: retryBtn, busyLabel: 'Retrying…'}, () => onRetry());
        if (
          shouldRestoreFocus
          && this._isActiveSession(sessionSeq)
          && typeof document !== 'undefined'
          && (
            document.activeElement == null
            || document.activeElement === document.body
            || document.activeElement === this.dialog
          )
        ) {
          this._restoreFocusAfterRetry('banner');
        }
      });
      actions.append(retryBtn);
    }
    actions.append(makeButton('Dismiss', 'h3cl-btn h3cl-btn-quiet', () => this.clearStatus()));
    this.statusBanner.append(el('span', null, this.statusMessage), actions);
    this._syncMutationControls();
  }

  clearStatus() {
    this.statusMessage = '';
    this.statusIsError = false;
    this._statusIsLoadError = false;
    this.statusBanner.hidden = true;
    this.statusBanner.replaceChildren();
  }

  renderHintBanner() {
    const disabled = !this.canOpen();
    this.hintBanner.hidden = !disabled;
    this.hintBanner.textContent = disabled ? this.openDisabledReason() : '';
  }

  renderStorageTotal() {
    if (!this.storageTotalEl) return;
    if (!Number.isFinite(this.totalDiskBytes) || this.totalDiskBytes < 0) {
      this.storageTotalEl.hidden = true;
      this.storageTotalEl.textContent = '';
      return;
    }
    this.storageTotalEl.hidden = false;
    this.storageTotalEl.textContent = `Storage: ${formatDiskBytes(this.totalDiskBytes)}`;
  }

  _hydrateWorkspaceStorageTotal() {
    if (!this.isOpen || this._totalDiskInFlight) return;
    this._totalDiskInFlight = true;
    const token = ++this._totalDiskSeq;
    Promise.resolve()
      .then(() => this.adapter.request('/h3c/library/projects?include_projects=0&compute_total=1'))
      .then((data) => {
        if (token !== this._totalDiskSeq || !this.isOpen) return;
        if (data && data.ok !== false && Number.isFinite(data.total_disk_bytes)) {
          this.totalDiskBytes = data.total_disk_bytes;
          this.renderStorageTotal();
        }
      })
      .catch(() => {
        // Best-effort background warm-up; keep storage badge hidden on error.
      })
      .finally(() => {
        if (token === this._totalDiskSeq) this._totalDiskInFlight = false;
      });
  }

  renderViews() {
    for (const [key, , conditional] of VIEWS) {
      const btn = this.viewButtons[key];
      const count = this.counts[key] ?? 0;
      const selected = this.view === key;
      const countEl = btn.children[1];
      if (countEl) countEl.textContent = count > 0 ? `(${count})` : '';
      if (conditional) btn.hidden = count <= 0 && !selected;
    }
    this.viewsTablist?.sync(this.view);
    const extras = this.view === 'duplicates' ? selectDuplicateExtras(this.projects) : [];
    this.selectExtrasButton.hidden = this.view !== 'duplicates' || extras.length === 0;
  }

  renderFolders() {
    const normalized = (this.folders ?? []).map((item) =>
      typeof item === 'string' ? {name: item, count: null} : item);
    this.folders = normalized;
    const current = this.folder;
    this.folderSelect.replaceChildren();
    const allOpt = el('option', null, 'All folders');
    allOpt.value = '';
    this.folderSelect.append(allOpt);
    for (const folder of normalized) {
      const label = folder.count != null ? `${folder.name} (${folder.count})` : folder.name;
      const opt = el('option', null, label);
      opt.value = folder.name;
      this.folderSelect.append(opt);
    }
    this.folderSelect.value = normalized.some((f) => f.name === current) ? current : '';
    if (this.folderSelect.value !== current) this.folder = '';
    this.renderFolderButtons();
  }

  renderFolderButtons() {
    const hasCustomFolder = Boolean(this.folder && this.folder !== this.defaultFolder);
    this.exportFolderButton.hidden = !this.folder;
    this.renameFolderButton.hidden = !hasCustomFolder;
    this.deleteFolderButton.hidden = !hasCustomFolder;
    this._syncMutationControls();
  }

  openFolderEditor(mode, oldName = '', moveProjectId = null, moveProjectIds = null) {
    if (this.mutationLock.busy) return;
    if (mode === 'rename' && oldName === this.defaultFolder) return;
    this._closeMenu({restoreFocus: false});
    this.folderEditor = {mode, oldName, moveProjectId, moveProjectIds};
    this.confirmState = null;
    this.renderConfirmBar();
    this.renderFolderBar();
  }

  renderFolderBar() {
    const editor = this.folderEditor;
    this.folderBar.hidden = !editor;
    this.folderBar.replaceChildren();
    if (!editor) return;
    const label = editor.mode === 'rename' ? `Rename folder “${editor.oldName}”` : 'New folder';
    const input = el('input', 'h3cl-folder-input');
    input.type = 'text';
    input.value = editor.mode === 'rename' ? editor.oldName : '';
    input.placeholder = 'Folder name';
    input.setAttribute('aria-label', label);

    let submitBtn = null;
    const submit = () => {
      const name = input.value.trim();
      if (!name) return;
      const sessionSeq = this._sessionSeq;
      return runAsyncAction({
        button: submitBtn,
        busyLabel: editor.mode === 'rename' ? 'Renaming…' : 'Creating…',
        lock: this.mutationLock,
      }, async () => {
        this._clearMutationErrorStatus();
        try {
          let alreadyRefreshed = false;
          if (editor.mode === 'rename') {
            if (name !== editor.oldName) {
              await this.post('/h3c/library/folders', {action: 'rename', name: editor.oldName, new_name: name});
              if (this._destroyed || sessionSeq !== this._sessionSeq) return;
              if (this.folder === editor.oldName) this.folder = name;
              if (this.expandedFolder === editor.oldName) this.expandedFolder = name;
            }
          } else {
            await this.post('/h3c/library/folders', {action: 'create', name});
            if (this._destroyed || sessionSeq !== this._sessionSeq) return;
            if (editor.moveProjectId) {
              await this.postMeta(editor.moveProjectId, {folder: name});
              if (this._destroyed || sessionSeq !== this._sessionSeq) return;
            } else if (Array.isArray(editor.moveProjectIds) && editor.moveProjectIds.length) {
              await this.runBulk(editor.moveProjectIds, 'move', {folder: name, useLock: false});
              if (this._destroyed || sessionSeq !== this._sessionSeq) return;
              alreadyRefreshed = true;
            }
          }
          if (this._destroyed || sessionSeq !== this._sessionSeq) return;
          this.folderEditor = null;
          this.renderFolderBar();
          if (!alreadyRefreshed) {
            this.adapter.onMutated?.();
            await this.refresh();
          }
        } catch (error) {
          if (this._destroyed || sessionSeq !== this._sessionSeq) return;
          this.showStatus(error, true);
        }
      });
    };

    input.addEventListener('keydown', (event) => {
      event.stopPropagation();
      if (event.key === 'Enter') {
        event.preventDefault();
        submit();
      } else if (event.key === 'Escape') {
        event.preventDefault();
        if (this.mutationLock.busy) return;
        this.folderEditor = null;
        this.renderFolderBar();
      }
    });

    const actions = el('div', 'h3cl-banner-actions');
    submitBtn = makeButton(editor.mode === 'rename' ? 'Rename' : 'Create', 'h3cl-btn h3cl-btn-primary', submit);
    const cancelBtn = makeButton('Cancel', 'h3cl-btn h3cl-btn-quiet', () => {
      if (this.mutationLock.busy) return;
      this.folderEditor = null;
      this.renderFolderBar();
    });
    actions.append(submitBtn, cancelBtn);
    this.folderBar.append(el('span', null, label), input, actions);
    this._syncMutationControls();
    input.focus?.();
  }

  openConfirm(state) {
    if (this.mutationLock.busy) return;
    if (state?.kind === 'delete-folder' && state.folder === this.defaultFolder) return;
    this._closeMenu({restoreFocus: false});
    this.confirmState = state;
    this.folderEditor = null;
    this.renderFolderBar();
    this.renderConfirmBar();
  }

  renderConfirmBar() {
    const state = this.confirmState;
    this.confirmBar.hidden = !state;
    this.confirmBar.replaceChildren();
    if (!state) {
      this.confirmFocus?.deactivate({restoreFocus: true});
      return;
    }

    if (state.kind === 'delete-cast-asset') {
      const asset = state.asset;
      this.confirmBar.setAttribute('aria-label', `Confirm delete Cast asset ${asset.name}`);
      const copy = el('div', null);
      copy.append(el('div', null, `Delete workspace Cast asset “${asset.name}”? Projects that already imported it will not be affected.`));
      const actions = el('div', 'h3cl-banner-actions');
      const cancelBtn = makeButton('Cancel', 'h3cl-btn', () => {
        if (this.mutationLock.busy) return;
        this.confirmState = null;
        this.renderConfirmBar();
      });
      const deleteAssetBtn = makeButton('Delete asset', 'h3cl-btn h3cl-btn-danger', () => {
        const sessionSeq = this._sessionSeq;
        let succeeded = false;
        return runAsyncAction({
          button: deleteAssetBtn,
          busyLabel: 'Deleting…',
          lock: this.mutationLock,
          onBusyChange: (busy) => {
            if (!busy && succeeded && !this._destroyed && sessionSeq === this._sessionSeq && this.confirmState === state) {
              this.confirmState = null;
              this.renderConfirmBar();
            }
          },
        }, async () => {
          this._clearMutationErrorStatus();
          try {
            await deleteCastAsset(this._castFetch(), asset.id);
            if (this._destroyed || sessionSeq !== this._sessionSeq) return;
            if (this.editingCastAssetId === asset.id) this.editingCastAssetId = null;
            this.showStatus(`Deleted “${asset.name}” from Workspace Cast Library.`, false);
            await this.refresh();
            if (this._destroyed || sessionSeq !== this._sessionSeq) return;
            succeeded = true;
          } catch (error) {
            if (this._destroyed || sessionSeq !== this._sessionSeq) return;
            this.showStatus(error, true);
          }
        });
      });
      actions.append(cancelBtn, deleteAssetBtn);
      this.confirmBar.append(copy, actions);
      this._syncMutationControls();
      this.confirmFocus?.activate({initialFocus: cancelBtn});
      return;
    }

    if (state.kind === 'delete-folder') {
      this.confirmBar.setAttribute('aria-label', `Confirm delete folder ${state.folder}`);
      const destinations = this.folderOptionNames().filter((name) => name !== state.folder);
      if (!destinations.length) destinations.push(this.defaultFolder);
      const defaultDest = destinations.includes(this.defaultFolder) ? this.defaultFolder : destinations[0];

      const copy = el('div', 'h3cl-delete-folder-copy');
      const msg = el('span', null, `Delete folder “${state.folder}”? Move its projects to:`);
      const destSelect = el('select', 'h3cl-select h3cl-delete-folder-dest');
      destSelect.setAttribute('aria-label', `Move projects from ${state.folder} to folder`);
      for (const name of destinations) {
        const opt = el('option', null, name);
        opt.value = name;
        destSelect.append(opt);
      }
      destSelect.value = defaultDest;
      copy.append(msg, destSelect);

      const actions = el('div', 'h3cl-banner-actions');
      const cancelBtn = makeButton('Cancel', 'h3cl-btn', () => {
        if (this.mutationLock.busy) return;
        this.confirmState = null;
        this.renderConfirmBar();
      });
      const deleteFolderBtn = makeButton('Delete folder', 'h3cl-btn h3cl-btn-danger', () => {
        const sessionSeq = this._sessionSeq;
        let succeeded = false;
        return runAsyncAction({
          button: deleteFolderBtn,
          busyLabel: 'Deleting…',
          lock: this.mutationLock,
          onBusyChange: (busy) => {
            if (!busy && succeeded && !this._destroyed && sessionSeq === this._sessionSeq && this.confirmState === state) {
              this.confirmState = null;
              this.renderConfirmBar();
            }
          },
        }, async () => {
          this._clearMutationErrorStatus();
          const moveTo = destSelect.value || defaultDest;
          try {
            await this.post('/h3c/library/folders', {action: 'delete', name: state.folder, move_to: moveTo});
            if (this._destroyed || sessionSeq !== this._sessionSeq) return;
            if (this.folder === state.folder) this.folder = '';
            if (this.expandedFolder === state.folder) {
              this.expandedFolder = null;
              this.projects = [];
            }
            this.adapter.onMutated?.();
            await this.refresh();
            if (this._destroyed || sessionSeq !== this._sessionSeq) return;
            succeeded = true;
          } catch (error) {
            if (this._destroyed || sessionSeq !== this._sessionSeq) return;
            this.showStatus(error, true);
          }
        });
      });
      actions.append(cancelBtn, deleteFolderBtn);
      this.confirmBar.append(copy, actions);
      this._syncMutationControls();
      this.confirmFocus?.activate({initialFocus: destSelect});
      return;
    }

    this.confirmBar.setAttribute('aria-label', 'Confirm permanent deletion');
    const targets = state.projects ?? [];
    const label = targets.length === 1
      ? `Permanently delete “${displayTitleOf(targets[0])}”? This cannot be undone.`
      : `Permanently delete ${targets.length} projects? This cannot be undone.`;
    const copy = el('div', null);
    copy.append(el('div', null, label));

    let deleteMediaCheckbox = null;
    if (this.supportsDeleteMediaOption()) {
      const optLabel = el('label', 'h3cl-delete-media');
      deleteMediaCheckbox = el('input');
      deleteMediaCheckbox.type = 'checkbox';
      deleteMediaCheckbox.checked = false;
      optLabel.append(deleteMediaCheckbox, el('span', null, 'Also delete unreferenced rendered videos & takes from disk'));
      copy.append(optLabel);
    }

    const actions = el('div', 'h3cl-banner-actions');
    const cancelBtn = makeButton('Cancel', 'h3cl-btn', () => {
      if (this.mutationLock.busy) return;
      this.confirmState = null;
      this.renderConfirmBar();
    });
    const deletePermBtn = makeButton('Delete permanently', 'h3cl-btn h3cl-btn-danger', () => {
      const sessionSeq = this._sessionSeq;
      return runAsyncAction({
        button: deletePermBtn,
        busyLabel: 'Deleting…',
        lock: this.mutationLock,
        onBusyChange: (busy) => {
          if (!busy && !this._destroyed && sessionSeq === this._sessionSeq && this.confirmState === state) {
            this.confirmState = null;
            this.renderConfirmBar();
          }
        },
      }, async () => {
        const deleteMedia = deleteMediaCheckbox ? Boolean(deleteMediaCheckbox.checked) : undefined;
        if (targets.length === 1) {
          await this.deleteSingle(targets[0].id, deleteMedia, {useLock: false});
        } else {
          await this.runBulk(targets.map((p) => p.id), 'delete', {deleteMedia, useLock: false});
        }
      });
    });
    actions.append(cancelBtn, deletePermBtn);
    this.confirmBar.append(copy, actions);
    this._syncMutationControls();
    this.confirmFocus?.activate({initialFocus: deleteMediaCheckbox ?? cancelBtn});
  }

  async post(path, body = {}) {
    const result = await this.adapter.request(path, body);
    if (result && result.ok === false) throw new Error(result.error || 'Library request failed.');
    return result ?? {ok: true};
  }

  async postMeta(id, fields) {
    const clientId = String(this.adapter.clientId?.() ?? '').trim();
    const body = clientId ? {...fields, client_id: clientId} : {...fields};
    return this.post(`/h3c/library/projects/${encodeURIComponent(id)}/meta`, body);
  }

  toggleFolder(folderName) {
    this.clearStatus();
    if (this.expandedFolder === folderName) {
      this.expandedFolder = null;
      this.folder = '';
      this.folderLoading = null;
      this.loading = false;
      this.loadError = null;
      this.projects = [];
      this.selected.clear();
      this.focusedIndex = 0;
      this.renamingId = null;
      this._closeMenu({restoreFocus: false});
      this.moveOpenId = null;
      this.requestSeq += 1;
      this.renderFolders();
      this.renderBulkBar();
      this.renderList();
      return null;
    }
    if (this.folder && this.folder !== folderName) {
      this.folder = '';
    }
    this.expandedFolder = folderName;
    this.folderLoading = folderName;
    this.projects = [];
    this.selected.clear();
    this.focusedIndex = 0;
    this.renamingId = null;
    this._closeMenu({restoreFocus: false});
    this.moveOpenId = null;
    this.renderFolders();
    this.renderBulkBar();
    this.renderList();
    return this.refresh();
  }

  _castFetch() {
    return this.adapter.castFetch ?? this.adapter.fetch ?? globalThis.fetch;
  }

  setMode(mode) {
    const next = mode === 'cast' ? 'cast' : 'projects';
    if (this.mode === next) return;
    this._closeMenu({restoreFocus: false});
    this.clearStatus();
    this.mode = next;
    this.editingCastAssetId = null;
    this.confirmState = null;
    this.folderEditor = null;
    this.renderConfirmBar();
    this.renderFolderBar();
    this._syncModeChrome();
    this.refresh();
  }

  setCastKind(kind) {
    const next = CAST_ASSET_KINDS.includes(kind) ? kind : '';
    if (this.castKind === next) return;
    this.castKind = next;
    this.editingCastAssetId = null;
    this.renderCastFilters();
    this.refresh();
  }

  _syncModeChrome() {
    const isCast = this.mode === 'cast';
    for (const [key, btn] of Object.entries(this.modeButtons ?? {})) {
      btn.setAttribute('aria-pressed', String(key === this.mode));
    }
    if (this.searchInput) {
      this.searchInput.placeholder = isCast ? 'Search cast assets…' : 'Search projects…';
      this.searchInput.setAttribute('aria-label', isCast ? 'Search cast assets' : 'Search projects');
    }
    if (this.newProjectButton) this.newProjectButton.hidden = isCast;
    if (this.viewsRowEl) this.viewsRowEl.hidden = isCast;
    if (this.controlsEl) this.controlsEl.hidden = isCast;
    if (this.castFiltersEl) this.castFiltersEl.hidden = !isCast;
    if (isCast && this.bulkBar) this.bulkBar.hidden = true;
    this.renderCastFilters();
  }

  renderCastFilters() {
    for (const [kKey, btn] of Object.entries(this.castKindButtons ?? {})) {
      btn.setAttribute('aria-pressed', String(this.castKind === kKey));
      const countEl = btn.querySelector?.('.h3cl-pill-count');
      if (countEl) {
        const count = kKey ? (this.castCounts?.[kKey] ?? 0) : (this.castCounts?.all ?? 0);
        countEl.textContent = String(count);
      }
    }
  }

  _findCastEditButton(assetId) {
    if (!this.listEl || !assetId) return null;
    for (const row of this.listEl.querySelectorAll?.('.h3cl-cast-row') ?? []) {
      if (row?.dataset?.castAssetId === assetId) {
        return row.querySelector?.('[data-action="edit-cast-asset"]') ?? null;
      }
    }
    return null;
  }

  async refreshCastAssets() {
    if (this._destroyed) return null;
    const seq = ++this.requestSeq;
    const sessionSeq = this._sessionSeq;
    this.loading = true;
    this.loadError = null;
    this.renderList();
    try {
      const data = await fetchCastAssets(this._castFetch(), {
        q: this.query,
        kind: this.castKind,
      });
      if (this._destroyed || seq !== this.requestSeq || sessionSeq !== this._sessionSeq) return data;
      this.castAssets = Array.isArray(data?.assets) ? data.assets : [];
      if (data?.counts && typeof data.counts === 'object') {
        this.castCounts = {all: 0, character: 0, place: 0, prop: 0, ...data.counts};
      } else if (!this.castKind) {
        const nextCounts = {all: this.castAssets.length, character: 0, place: 0, prop: 0};
        for (const a of this.castAssets) {
          if (a?.kind && Object.prototype.hasOwnProperty.call(nextCounts, a.kind)) nextCounts[a.kind] += 1;
        }
        this.castCounts = nextCounts;
      }
      this.loading = false;
      this.loadError = null;
      if (this._statusIsLoadError) this.clearStatus();
      this.renderCastFilters();
      this.renderList();
      return data;
    } catch (error) {
      if (!this._destroyed && seq === this.requestSeq && sessionSeq === this._sessionSeq) {
        this.loading = false;
        const message = formatUserError(error, 'Could not load workspace Cast assets.');
        this.loadError = message;
        this.showStatus(error, true, {onRetry: () => this.refresh(), isLoadError: true, fallback: 'Could not load workspace Cast assets.'});
        this.renderList();
      }
      return null;
    } finally {
      if (!this._destroyed && seq === this.requestSeq && sessionSeq === this._sessionSeq) {
        this.loading = false;
        this.listEl?.removeAttribute?.('aria-busy');
      }
    }
  }

  renderCastAssetsList() {
    this.listEl.replaceChildren();
    this.listEl.setAttribute('role', 'list');
    this.listEl.setAttribute('aria-label', 'Workspace Cast assets');
    if (this.loading) this.listEl.setAttribute('aria-busy', 'true');
    else this.listEl.removeAttribute('aria-busy');

    if (!this.castAssets.length) {
      if (this.loading) {
        this.listEl.append(el('div', 'h3cl-empty h3cl-loading', 'Loading workspace Cast assets…'));
        this.announcer?.announce('Loading workspace Cast assets…', {politeness: 'polite', dedupe: true});
      } else if (this.loadError) {
        this.announcer?.clear();
        this.listEl.append(this._renderInlineError(this.loadError));
        this._syncMutationControls();
      } else {
        this.announcer?.clear();
        const msg = this.query.trim() || this.castKind
          ? 'No saved Cast assets match this filter.'
          : 'No saved Cast assets yet. Save any character, place, or prop from the Cast panel with “Save to Library”.';
        this.listEl.append(el('div', 'h3cl-empty', msg));
      }
      return;
    }

    if (!this.loading) this.announcer?.clear();

    for (const asset of this.castAssets) {
      const row = el('div', 'h3cl-cast-row');
      row.setAttribute('role', 'listitem');
      row.dataset.castAssetId = asset.id;

      const top = el('div', 'h3cl-cast-row-top');
      const firstPic = Array.isArray(asset.pictures) ? asset.pictures[0] : null;
      const thumbUrl = firstPic?.media_url || (firstPic?.filename ? castAssetMediaUrl(asset.id, firstPic.filename) : '');
      let thumb;
      if (thumbUrl) {
        thumb = el('img', 'h3cl-cast-thumb');
        thumb.alt = '';
        thumb.loading = 'lazy';
        let failed = false;
        thumb.addEventListener('error', () => {
          if (failed || !thumb.parentNode) return;
          failed = true;
          const fallback = el('span', 'h3cl-cast-mark', '◇');
          fallback.setAttribute('aria-hidden', 'true');
          if (typeof thumb.replaceWith === 'function') thumb.replaceWith(fallback);
          else thumb.parentNode.replaceChild(fallback, thumb);
        }, {once: true});
        thumb.src = thumbUrl;
      } else {
        thumb = el('span', 'h3cl-cast-mark', '◇');
        thumb.setAttribute('aria-hidden', 'true');
      }

      const main = el('div', 'h3cl-cast-main');
      const titleLine = el('div', 'h3cl-cast-title-line');
      titleLine.append(
        el('span', 'h3cl-cast-name', asset.name),
        el('span', 'h3cl-cast-kind', asset.kind || 'character'),
        el('span', 'h3cl-cast-meta', formatCastAssetMediaSummary(asset)),
      );
      main.append(titleLine);
      if (asset.description) {
        main.append(el('div', 'h3cl-cast-desc', asset.description));
      }
      if (asset.voice) {
        main.append(el('div', 'h3cl-cast-meta', `Voice: ${asset.voice}`));
      }
      if (Array.isArray(asset.tags) && asset.tags.length) {
        const tagsWrap = el('div', 'h3cl-cast-tags');
        for (const tag of asset.tags) tagsWrap.append(el('span', 'h3cl-cast-tag', tag));
        main.append(tagsWrap);
      }

      const actions = el('div', 'h3cl-cast-actions');
      if (typeof this.adapter.importCastAsset === 'function') {
        const importBtn = makeButton('Import', 'h3cl-btn h3cl-btn-primary', async () => {
          const sessionSeq = this._sessionSeq;
          await runAsyncAction({button: importBtn, busyLabel: 'Importing…', lock: this.mutationLock}, async () => {
            this._clearMutationErrorStatus();
            try {
              await this.adapter.importCastAsset(asset);
              if (this._destroyed || sessionSeq !== this._sessionSeq) return;
              this.showStatus(`Imported “${asset.name}” into the active project.`, false);
            } catch (error) {
              if (this._destroyed || sessionSeq !== this._sessionSeq) return;
              this.showStatus(error, true);
            }
          });
        }, {title: `Import ${asset.name} into the active project`});
        importBtn.dataset.action = 'import-cast-asset';
        actions.append(importBtn);
      }

      const isEditing = this.editingCastAssetId === asset.id;
      const editBtn = makeButton(isEditing ? 'Close' : 'Edit', 'h3cl-btn', () => {
        if (this.mutationLock.busy) return;
        const closing = isEditing;
        this.editingCastAssetId = closing ? null : asset.id;
        this.renderList();
        if (closing) this._findCastEditButton(asset.id)?.focus?.();
      }, {title: `Edit ${asset.name} metadata`});
      editBtn.dataset.action = 'edit-cast-asset';
      editBtn.setAttribute('aria-expanded', String(isEditing));

      const deleteBtn = makeButton('Delete', 'h3cl-btn h3cl-btn-danger-quiet', () => {
        this.openConfirm({kind: 'delete-cast-asset', asset});
      }, {title: `Delete ${asset.name} from workspace library`});
      deleteBtn.dataset.action = 'delete-cast-asset';

      actions.append(editBtn, deleteBtn);
      top.append(thumb, main, actions);
      row.append(top);

      if (isEditing) {
        row.append(this._renderCastAssetEditor(asset));
      }
      this.listEl.append(row);
    }
    this._syncMutationControls();
  }

  _renderCastAssetEditor(asset) {
    const form = el('div', 'h3cl-cast-editor');
    const closeEditor = ({restoreFocus = true} = {}) => {
      if (this.mutationLock.busy) return;
      this.editingCastAssetId = null;
      this.renderList();
      if (restoreFocus) this._findCastEditButton(asset.id)?.focus?.();
    };
    form.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        closeEditor({restoreFocus: true});
      }
    });
    const grid = el('div', 'h3cl-cast-editor-grid');

    const nameField = el('div', 'h3cl-cast-field');
    const nameInput = el('input', 'h3cl-cast-input');
    nameInput.type = 'text';
    nameInput.value = asset.name || '';
    nameInput.setAttribute('aria-label', 'Cast asset name');
    nameField.append(el('label', null, 'Name'), nameInput);

    const kindField = el('div', 'h3cl-cast-field');
    const kindSelect = el('select', 'h3cl-select');
    kindSelect.setAttribute('aria-label', 'Cast asset kind');
    for (const k of CAST_ASSET_KINDS) {
      const opt = el('option', null, k);
      opt.value = k;
      kindSelect.append(opt);
    }
    kindSelect.value = asset.kind || 'character';
    kindField.append(el('label', null, 'Kind'), kindSelect);
    grid.append(nameField, kindField);

    const descField = el('div', 'h3cl-cast-field');
    const descInput = el('textarea', 'h3cl-cast-textarea');
    descInput.rows = 2;
    descInput.value = asset.description || '';
    descInput.setAttribute('aria-label', 'Cast asset description');
    descField.append(el('label', null, 'Description'), descInput);

    const voiceField = el('div', 'h3cl-cast-field');
    const voiceInput = el('input', 'h3cl-cast-input');
    voiceInput.type = 'text';
    voiceInput.value = asset.voice || '';
    voiceInput.setAttribute('aria-label', 'Cast asset voice notes');
    voiceField.append(el('label', null, 'Voice notes'), voiceInput);

    const tagsField = el('div', 'h3cl-cast-field');
    const tagsInput = el('input', 'h3cl-cast-input');
    tagsInput.type = 'text';
    tagsInput.value = formatTagsInput(asset.tags);
    tagsInput.placeholder = 'hero, detective, season1';
    tagsInput.setAttribute('aria-label', 'Cast asset tags');
    tagsField.append(el('label', null, 'Tags (comma-separated)'), tagsInput);

    const footer = el('div', 'h3cl-banner-actions');
    const saveBtn = makeButton('Save changes', 'h3cl-btn h3cl-btn-primary', async () => {
      const cleanName = nameInput.value.trim();
      if (!cleanName) {
        this.showStatus('Cast asset name is required.', true);
        return;
      }
      const sessionSeq = this._sessionSeq;
      await runAsyncAction({button: saveBtn, busyLabel: 'Saving…', lock: this.mutationLock}, async () => {
        this._clearMutationErrorStatus();
        try {
          await updateCastAsset(this._castFetch(), asset.id, {
            name: cleanName,
            kind: kindSelect.value,
            description: descInput.value.trim(),
            voice: voiceInput.value.trim(),
            tags: parseTagsInput(tagsInput.value),
          });
          if (this._destroyed || sessionSeq !== this._sessionSeq) return;
          this.editingCastAssetId = null;
          this.showStatus(`Updated “${cleanName}” in Workspace Cast Library.`, false);
          await this.refresh();
        } catch (error) {
          if (this._destroyed || sessionSeq !== this._sessionSeq) return;
          this.showStatus(error, true);
        }
      });
    });
    saveBtn.dataset.action = 'save-cast-asset';
    const cancelBtn = makeButton('Cancel', 'h3cl-btn h3cl-btn-quiet', () => {
      closeEditor({restoreFocus: true});
    });
    footer.append(saveBtn, cancelBtn);
    form.append(grid, descField, voiceField, tagsField, footer);
    queueMicrotask(() => {
      if (!this._destroyed && this.editingCastAssetId === asset.id) {
        nameInput.focus?.();
      }
    });
    return form;
  }

  async refresh() {
    if (this._destroyed) return null;
    if (this.mode === 'cast') {
      return this.refreshCastAssets();
    }
    const seq = ++this.requestSeq;
    const sessionSeq = this._sessionSeq;
    this.loading = true;
    this.loadError = null;
    if (this.isFolderFirstMode() && this.expandedFolder && !this.projects.length) {
      this.folderLoading = this.expandedFolder;
    }
    this.renderList();
    const folderFirst = this.isFolderFirstMode();
    const targetFolder = folderFirst ? (this.expandedFolder || '') : this.folder;
    const includeProjects = folderFirst ? Boolean(this.expandedFolder) : true;
    const params = new URLSearchParams({
      q: this.query,
      view: this.view,
      folder: targetFolder,
      sort: this.sort,
      dir: this.dir,
      include_projects: includeProjects ? '1' : '0',
    });
    try {
      const data = await this.adapter.request(`/h3c/library/projects?${params.toString()}`);
      if (this._destroyed || seq !== this.requestSeq || sessionSeq !== this._sessionSeq) return data;
      if (data && data.ok === false) throw new Error(data.error || 'Could not load projects.');
      if (typeof data?.default_folder === 'string' && data.default_folder.trim()) {
        this.defaultFolder = data.default_folder.trim();
      }
      this.folders = Array.isArray(data?.folders) ? data.folders : [];
      if (Number.isFinite(data?.total_disk_bytes)) {
        this.totalDiskBytes = data.total_disk_bytes;
        this._totalDiskSeq += 1;
        this._totalDiskInFlight = false;
      } else {
        this.totalDiskBytes = null;
      }
      if (data?.counts && typeof data.counts === 'object') {
        this.counts = {...this.counts, ...data.counts};
      }
      const showEmptyFolders = this.view === 'active' || this.view === 'all';
      const expandedEntry = folderFirst && this.expandedFolder
        ? this.folders.find((f) => (typeof f === 'string' ? f : f?.name) === this.expandedFolder)
        : null;
      if (folderFirst && this.expandedFolder && this.folders.length > 0
        && (!expandedEntry || (!showEmptyFolders && expandedEntry.count === 0))) {
        this.expandedFolder = null;
        this.folder = '';
      }
      if (folderFirst && !this.expandedFolder) {
        this.projects = [];
      } else {
        this.projects = Array.isArray(data?.projects) ? data.projects : [];
      }
      this.folderLoading = null;
      this.loading = false;
      this.loadError = null;
      if (this._statusIsLoadError) this.clearStatus();
      const visibleIds = new Set(this.projects.map((p) => p.id));
      for (const id of [...this.selected]) {
        if (!visibleIds.has(id)) this.selected.delete(id);
      }
      if (this.focusedIndex >= this.projects.length) {
        this.focusedIndex = Math.max(0, this.projects.length - 1);
      }
      this.renderHintBanner();
      this.renderStorageTotal();
      if (data?.total_disk_bytes === null && this.counts.all > 0) {
        this._hydrateWorkspaceStorageTotal();
      }
      this.renderViews();
      this.renderFolders();
      this.renderList();
      this.renderBulkBar();
      return data;
    } catch (error) {
      if (!this._destroyed && seq === this.requestSeq && sessionSeq === this._sessionSeq) {
        this.loading = false;
        this.folderLoading = null;
        const message = formatUserError(error, 'Could not load projects.');
        this.loadError = message;
        this.showStatus(error, true, {onRetry: () => this.refresh(), isLoadError: true, fallback: 'Could not load projects.'});
        this.renderList();
      }
      return null;
    } finally {
      if (!this._destroyed && seq === this.requestSeq && sessionSeq === this._sessionSeq) {
        this.loading = false;
        this.listEl?.removeAttribute?.('aria-busy');
      }
    }
  }

  _renderInlineError(message) {
    const wrap = el('div', 'h3cl-empty h3cl-empty-error');
    wrap.setAttribute('role', 'alert');
    wrap.append(el('div', 'h3cl-empty-error-msg', formatUserError(message, 'Could not load projects.')));
    const retryBtn = makeButton('Retry', 'h3cl-btn h3cl-retry-btn', async () => {
      const shouldRestoreFocus = typeof document !== 'undefined' && document.activeElement === retryBtn;
      const sessionSeq = this._sessionSeq;
      await runAsyncAction({button: retryBtn, busyLabel: 'Retrying…'}, () => this.refresh());
      if (
        shouldRestoreFocus
        && this._isActiveSession(sessionSeq)
        && typeof document !== 'undefined'
        && (
          document.activeElement == null
          || document.activeElement === document.body
          || document.activeElement === this.dialog
        )
      ) {
        this._restoreFocusAfterRetry('list');
      }
    });
    wrap.append(retryBtn);
    return wrap;
  }

  emptyMessage() {
    return this.query.trim()
      ? `No projects match “${this.query.trim()}”.`
      : this.view === 'trash' ? 'Trash is empty.'
      : this.view === 'archived' ? 'No archived projects.'
      : this.view === 'pinned' ? 'No pinned projects.'
      : this.view === 'duplicates' ? 'No duplicate projects found.'
      : this.view === 'empty' ? 'No empty projects found.'
      : 'No projects yet. Start with + New project.';
  }

  renderList() {
    this._destroyActiveMenu({restoreFocus: false});
    this._renderedRows = [];
    if (this.mode === 'cast') {
      this.renderCastAssetsList();
      return;
    }
    if (this.isFolderFirstMode()) {
      this.renderFolderGroups();
      return;
    }
    this.listEl.replaceChildren();
    this.listEl.setAttribute('role', 'list');
    this.listEl.setAttribute('aria-label', 'Projects');
    if (this.loading) this.listEl.setAttribute('aria-busy', 'true');
    else this.listEl.removeAttribute('aria-busy');
    const currentId = this.adapter.currentId?.() ?? null;
    const canOpen = this.canOpen();

    if (!this.projects.length) {
      if (this.loading) {
        this.listEl.append(el('div', 'h3cl-empty h3cl-loading', 'Loading projects…'));
        this.announcer?.announce('Loading projects…', {politeness: 'polite', dedupe: true});
      } else if (this.loadError) {
        this.announcer?.clear();
        this.listEl.append(this._renderInlineError(this.loadError));
        this._syncMutationControls();
      } else {
        this.announcer?.clear();
        this.listEl.append(el('div', 'h3cl-empty', this.emptyMessage()));
      }
      return;
    }

    if (!this.loading) this.announcer?.clear();

    for (let index = 0; index < this.projects.length; index += 1) {
      const row = this.renderProjectRow(this.projects[index], index, currentId, canOpen);
      this._renderedRows.push(row);
      this.listEl.append(row);
    }
    this._syncMutationControls();
    this._activeMenuHandle?.focusItem(0);
  }

  _focusedFolderSummaryName() {
    if (typeof document === 'undefined' || !this.listEl) return null;
    const active = document.activeElement;
    if (!active || !this.listEl.contains(active)) return null;
    const toggle = active.closest?.('.h3cl-folder-toggle')
      ?? (active.classList?.contains?.('h3cl-folder-toggle') ? active : null);
    if (!toggle) return null;
    const group = toggle.closest?.('.h3cl-folder-group') ?? toggle.parentNode?.parentNode;
    return group?.dataset?.folder ?? null;
  }

  _findFolderSummary(folderName) {
    if (!this.listEl || !folderName) return null;
    for (const group of this.listEl.querySelectorAll?.('.h3cl-folder-group') ?? []) {
      if (group?.dataset?.folder === folderName) {
        return group.querySelector?.('.h3cl-folder-toggle') ?? null;
      }
    }
    return null;
  }

  _findMoreButton(projectId) {
    if (!this.listEl || !projectId) return null;
    for (const row of this.listEl.querySelectorAll?.('.h3cl-row') ?? []) {
      if (row?.dataset?.id === projectId) {
        return row.querySelector?.('.h3cl-more-btn') ?? null;
      }
    }
    return null;
  }

  renderFolderGroups() {
    this._destroyActiveMenu({restoreFocus: false});
    const focusedSummaryFolder = this._focusedFolderSummaryName();
    this.listEl.replaceChildren();
    this.listEl.removeAttribute('role');
    this.listEl.setAttribute('aria-label', 'Project folders');
    if (this.loading) this.listEl.setAttribute('aria-busy', 'true');
    else this.listEl.removeAttribute('aria-busy');
    const currentId = this.adapter.currentId?.() ?? null;
    const canOpen = this.canOpen();

    const showEmptyFolders = this.view === 'active' || this.view === 'all';
    const visibleFolders = (this.folders ?? []).filter((folder) =>
      showEmptyFolders || folder.count == null || folder.count > 0);

    if (!visibleFolders.length) {
      if (this.loading) {
        this.listEl.append(el('div', 'h3cl-empty h3cl-loading', 'Loading projects…'));
        this.announcer?.announce('Loading projects…', {politeness: 'polite', dedupe: true});
      } else if (this.loadError) {
        this.announcer?.clear();
        this.listEl.append(this._renderInlineError(this.loadError));
        this._syncMutationControls();
      } else {
        this.announcer?.clear();
        this.listEl.append(el('div', 'h3cl-empty', this.emptyMessage()));
      }
      return;
    }

    let announcedFolderLoading = false;
    for (let folderIdx = 0; folderIdx < visibleFolders.length; folderIdx += 1) {
      const folder = visibleFolders[folderIdx];
      const isDefault = folder.name === this.defaultFolder;
      const isExpanded = this.expandedFolder === folder.name;
      const group = el('div', 'h3cl-folder-group');
      group.dataset.folder = folder.name;
      group.dataset.expanded = String(isExpanded);

      const safeFolderId = String(folder.name ?? '').replace(/[^A-Za-z0-9_-]+/g, '-').replace(/^-+|-+$/g, '') || `folder-${folderIdx}`;
      const bodyId = `${this.idPrefix}-folder-body-${folderIdx}-${safeFolderId}`;

      const header = el('div', 'h3cl-folder-summary');
      const toggleBtn = el('button', 'h3cl-folder-toggle');
      toggleBtn.type = 'button';
      toggleBtn.setAttribute('aria-expanded', String(isExpanded));
      toggleBtn.setAttribute('aria-controls', bodyId);

      const chevron = el('span', 'h3cl-folder-chevron');
      chevron.append(icon('chevron'));
      const folderIcon = el('span', 'h3cl-folder-icon');
      folderIcon.append(icon('folder'));
      const folderName = el('span', 'h3cl-folder-name', folder.name);
      toggleBtn.append(chevron, folderIcon, folderName);

      if (folder.count != null) {
        const countLabel = `${folder.count} ${folder.count === 1 ? 'project' : 'projects'}`;
        toggleBtn.append(el('span', 'h3cl-folder-count', countLabel));
      }
      toggleBtn.addEventListener('click', (event) => {
        event.preventDefault();
        this.toggleFolder(folder.name);
      });

      const folderActions = el('span', 'h3cl-folder-actions');
      if (isDefault) {
        folderActions.append(el('span', 'h3cl-tag h3cl-folder-default', 'Default'));
      } else {
        folderActions.append(
          makeButton('Export dataset', 'h3cl-btn h3cl-btn-quiet', () => {
            this.openDatasetExport({mode: 'folder', folder: folder.name});
          }, {title: `Export dataset corpus for folder ${folder.name}`, ariaLabel: `Export dataset for folder ${folder.name}`}),
          makeButton('Rename', 'h3cl-btn h3cl-btn-quiet', () => {
            this.openFolderEditor('rename', folder.name);
          }, {title: `Rename folder ${folder.name}`, ariaLabel: `Rename folder ${folder.name}`}),
          makeButton('Delete', 'h3cl-btn h3cl-btn-danger-quiet', () => {
            this.openConfirm({kind: 'delete-folder', folder: folder.name});
          }, {title: `Delete folder ${folder.name}`, ariaLabel: `Delete folder ${folder.name}`}),
        );
      }
      header.append(toggleBtn, folderActions);
      group.append(header);

      const body = el('div', 'h3cl-folder-body');
      body.id = bodyId;
      body.setAttribute('role', 'list');
      body.setAttribute('aria-label', `${folder.name} projects`);
      body.hidden = !isExpanded;
      if (isExpanded) {
        if (this.folderLoading === folder.name) {
          body.append(el('div', 'h3cl-folder-loading', 'Loading…'));
          this.announcer?.announce(`Loading ${folder.name} projects…`, {politeness: 'polite', dedupe: true});
          announcedFolderLoading = true;
        } else if (this.loadError && !this.projects.length) {
          body.append(this._renderInlineError(this.loadError));
        } else if (!this.projects.length) {
          body.append(el('div', 'h3cl-folder-empty', 'No projects in this folder.'));
        } else {
          for (let index = 0; index < this.projects.length; index += 1) {
            const row = this.renderProjectRow(this.projects[index], index, currentId, canOpen);
            this._renderedRows.push(row);
            body.append(row);
          }
        }
      }
      group.append(body);

      this.listEl.append(group);
    }
    if (!announcedFolderLoading && !this.loading) {
      this.announcer?.clear();
    }
    this._syncMutationControls();
    if (this._activeMenuHandle) {
      this._activeMenuHandle.focusItem(0);
    } else if (focusedSummaryFolder && !this.renamingId) {
      this._findFolderSummary(focusedSummaryFolder)?.focus?.();
    }
  }

  renderProjectRow(project, index, currentId, canOpen) {
    const title = displayTitleOf(project);
    const isCurrent = Boolean(currentId && project.id === currentId);
    const isTrashed = this.view === 'trash' || project.trashed_at != null;
    const isRenaming = this.renamingId === project.id;
    const isMenuOpen = this.menuOpenId === project.id;
    const isMoveOpen = this.moveOpenId === project.id;

    const row = el('div', 'h3cl-row');
    row.dataset.id = project.id;
    row.dataset.index = String(index);
    row.dataset.focused = String(index === this.focusedIndex);
    if (isCurrent) row.dataset.current = 'true';
    if (isMenuOpen || isMoveOpen) row.dataset.menuOpen = 'true';
    row.setAttribute('role', 'listitem');
    row.dataset.selected = String(this.selected.has(project.id));

    const checkbox = el('input', 'h3cl-check');
    checkbox.type = 'checkbox';
    checkbox.dataset.id = project.id;
    checkbox.checked = this.selected.has(project.id);
    checkbox.setAttribute('aria-label', `Select ${title}`);
    checkbox.addEventListener('click', (event) => event.stopPropagation());
    checkbox.addEventListener('change', () => {
      if (checkbox.checked) this.selected.add(project.id);
      else this.selected.delete(project.id);
      row.dataset.selected = String(checkbox.checked);
      this.renderBulkBar();
    });

    const pinBtn = el('button', 'h3cl-pin');
    pinBtn.type = 'button';
    pinBtn.setAttribute('aria-pressed', String(Boolean(project.pinned)));
    pinBtn.setAttribute('aria-label', project.pinned ? `Unpin ${title}` : `Pin ${title}`);
    pinBtn.title = project.pinned ? 'Unpin project' : 'Pin project';
    pinBtn.append(icon('pin'));
    pinBtn.addEventListener('click', (event) => {
      event.preventDefault();
      event.stopPropagation();
      this.togglePin(project, {button: pinBtn});
    });

    const main = el(isRenaming ? 'div' : 'button', 'h3cl-main');
    if (!isRenaming) main.type = 'button';
    if (!canOpen || isTrashed) {
      main.setAttribute('aria-disabled', 'true');
      if (!canOpen) main.title = this.openDisabledReason();
    } else {
      main.title = `Open ${title}`;
    }
    main.addEventListener('click', () => {
      this.focusedIndex = index;
      if (this.renamingId === project.id || !canOpen || isTrashed) return;
      this.openRow(project, {button: main});
    });

    const titleLine = el(isRenaming ? 'div' : 'span', 'h3cl-title-line');
    if (isRenaming) {
      const renameWrap = el('div', 'h3cl-rename-wrap');
      const renameInput = el('input', 'h3cl-rename-input');
      renameInput.type = 'text';
      renameInput.value = title;
      renameInput.setAttribute('aria-label', 'Rename project');
      renameInput.addEventListener('click', (event) => event.stopPropagation());
      let saveRenameBtn = null;
      renameInput.addEventListener('keydown', (event) => {
        event.stopPropagation();
        if (event.key === 'Enter') {
          event.preventDefault();
          this.commitRename(project, renameInput.value, {button: saveRenameBtn});
        } else if (event.key === 'Escape') {
          event.preventDefault();
          if (this.mutationLock.busy) return;
          this.renamingId = null;
          this.renderList();
        }
      });
      saveRenameBtn = makeButton('Save', 'h3cl-btn h3cl-btn-primary', () =>
        this.commitRename(project, renameInput.value, {button: saveRenameBtn}));
      const cancelRenameBtn = makeButton('Cancel', 'h3cl-btn h3cl-btn-quiet', () => {
        if (this.mutationLock.busy) return;
        this.renamingId = null;
        this.renderList();
      });
      renameWrap.append(renameInput, saveRenameBtn, cancelRenameBtn);
      titleLine.append(renameWrap);
      queueMicrotask(() => {
        renameInput.focus?.();
        renameInput.select?.();
      });
    } else {
      titleLine.append(el('span', 'h3cl-title', title));
      if (isCurrent) titleLine.append(el('span', 'h3cl-current', 'Current'));
      if (project.is_checkpoint && project.checkpoint_name) {
        titleLine.append(el('span', 'h3cl-tag', `Checkpoint: ${project.checkpoint_name}`));
      }
      if (project.is_duplicate) {
        titleLine.append(el('span', 'h3cl-tag h3cl-tag-dup', 'Duplicate'));
      }
    }

    const sub = el('span', 'h3cl-sub');
    if (project.folder) {
      const pill = el('span', 'h3cl-folder-pill');
      pill.append(icon('folder'), el('span', null, project.folder));
      sub.append(pill);
    }
    if (project.rendered != null) {
      sub.append(el('span', null, `${project.rendered} rendered`));
    }
    if (project.status && !['saved', 'ok'].includes(project.status)) {
      sub.append(el('span', null, project.status));
    }
    main.append(titleLine, sub);

    const stats = el('div', 'h3cl-stats');
    const clips = Number(project.boxes ?? 0);
    stats.append(el('span', 'h3cl-clips', `${clips} ${clips === 1 ? 'clip' : 'clips'}`));
    const diskSize = Number.isFinite(project.disk_bytes) ? formatDiskBytes(project.disk_bytes) : '';
    const rel = formatRelativeTime(project.updated);
    if (diskSize || rel) {
      const meta = el('span', 'h3cl-stats-meta');
      if (diskSize) meta.append(el('span', 'h3cl-size', diskSize));
      if (rel) meta.append(el('span', null, rel));
      stats.append(meta);
    }

    const actions = el('div', 'h3cl-actions');
    if (isTrashed) {
      const restoreBtn = makeButton('Restore', 'h3cl-btn h3cl-btn-quiet', () =>
        this.restoreProject(project.id, {button: restoreBtn}));
      actions.append(
        restoreBtn,
        makeButton('Delete permanently', 'h3cl-btn h3cl-btn-danger-quiet', () => {
          this.openConfirm({kind: 'delete-projects', projects: [project]});
        }),
      );
    } else {
      actions.append(
        makeButton('Rename', 'h3cl-btn h3cl-btn-quiet', () => {
          if (this.mutationLock.busy) return;
          this.renamingId = project.id;
          this._closeMenu({restoreFocus: false});
          this.moveOpenId = null;
          this.renderList();
        }),
      );
      if (isMoveOpen) {
        const moveSelect = el('select', 'h3cl-select h3cl-move-select');
        moveSelect.setAttribute('aria-label', `Move ${title} to folder`);
        const promptOpt = el('option', null, 'Move to…');
        promptOpt.value = '__prompt__';
        moveSelect.append(promptOpt);
        for (const folderName of this.folderOptionNames()) {
          const opt = el('option', null, folderName);
          opt.value = folderName;
          moveSelect.append(opt);
        }
        const newOpt = el('option', null, '+ New folder…');
        newOpt.value = '__new__';
        moveSelect.append(newOpt);
        moveSelect.value = '__prompt__';
        moveSelect.addEventListener('click', (event) => event.stopPropagation());
        moveSelect.addEventListener('change', async () => {
          if (this.mutationLock.busy) return;
          const chosen = moveSelect.value;
          this.moveOpenId = null;
          if (chosen === '__prompt__') return;
          if (chosen === '__new__') {
            this.openFolderEditor('create', '', project.id);
            this.renderList();
            return;
          }
          await this.moveProject(project.id, chosen);
        });
        actions.append(moveSelect);
      } else {
        actions.append(
          makeButton('Move', 'h3cl-btn h3cl-btn-quiet', () => {
            if (this.mutationLock.busy) return;
            this.moveOpenId = project.id;
            this._closeMenu({restoreFocus: false});
            this.renderList();
          }),
        );
      }

      const moreBtn = makeButton('', 'h3cl-btn h3cl-btn-quiet h3cl-more-btn', () => {
        if (this.mutationLock.busy) return;
        if (this.menuOpenId === project.id) {
          this._closeMenu({restoreFocus: true, reason: 'toggle'});
        } else {
          this.menuOpenId = project.id;
          this.moveOpenId = null;
          this.renderList();
        }
      }, {title: 'More actions', ariaLabel: `More actions for ${title}`, iconName: 'more'});
      moreBtn.setAttribute('aria-haspopup', 'menu');
      moreBtn.setAttribute('aria-expanded', String(isMenuOpen));
      actions.append(moreBtn);

      if (isMenuOpen) {
        const menu = el('div', 'h3cl-menu');
        const dupBtn = makeButton('Duplicate', 'h3cl-btn h3cl-btn-quiet', () =>
          this.duplicateProject(project.id));
        const exportArchiveBtn = makeButton('Export archive', 'h3cl-btn h3cl-btn-quiet', () =>
          this.exportProjectArchive(project));
        const archiveBtn = makeButton(project.archived ? 'Unarchive' : 'Archive', 'h3cl-btn h3cl-btn-quiet', () =>
          this.setArchived(project.id, !project.archived));
        const trashBtn = makeButton('Move to Trash', 'h3cl-btn h3cl-btn-danger-quiet', () =>
          this.trashProject(project.id));
        const items = [dupBtn, exportArchiveBtn, archiveBtn, trashBtn];
        menu.append(...items);
        actions.append(menu);
        this._activeMenuContext = {menu, row, trigger: moreBtn, projectId: project.id};
        this._activeMenuHandle = bindMenuPopover({
          menu,
          trigger: moreBtn,
          items,
          itemRole: 'menuitem',
          label: `More actions for ${title}`,
          onClose: ({restoreFocus, reason} = {}) => this._closeMenu({restoreFocus, reason}),
        });
        this._bindMenuDismissListeners();
      }
    }

    row.append(checkbox, pinBtn, main, stats, actions);
    return row;
  }

  renderBulkBar() {
    const count = this.selected.size;
    this.bulkBar.hidden = count === 0;
    this.bulkBar.replaceChildren();
    if (count === 0) return;

    const ids = [...this.selected];
    const actions = el('div', 'h3cl-bulk-actions');
    if (this.view === 'trash') {
      const restoreBulkBtn = makeButton('Restore', 'h3cl-btn', () =>
        this.runBulk(ids, 'restore', {button: restoreBulkBtn, busyLabel: 'Restoring…'}));
      actions.append(
        restoreBulkBtn,
        makeButton('Delete permanently', 'h3cl-btn h3cl-btn-danger', () => {
          const targets = this.projects.filter((p) => this.selected.has(p.id));
          this.openConfirm({kind: 'delete-projects', projects: targets});
        }),
      );
    } else {
      const moveSelect = el('select', 'h3cl-select');
      moveSelect.setAttribute('aria-label', 'Move selected to folder');
      const placeholder = el('option', null, 'Move to folder…');
      placeholder.value = '__prompt__';
      moveSelect.append(placeholder);
      for (const folderName of this.folderOptionNames()) {
        const opt = el('option', null, folderName);
        opt.value = folderName;
        moveSelect.append(opt);
      }
      const newOpt = el('option', null, '+ New folder…');
      newOpt.value = '__new__';
      moveSelect.append(newOpt);
      moveSelect.value = '__prompt__';
      moveSelect.addEventListener('change', () => {
        if (this.mutationLock.busy) return;
        if (moveSelect.value === '__prompt__') return;
        const folder = moveSelect.value;
        moveSelect.value = '__prompt__';
        if (folder === '__new__') {
          this.openFolderEditor('create', '', null, ids);
          return;
        }
        this.runBulk(ids, 'move', {folder});
      });
      const archiveAction = this.view === 'archived' ? 'unarchive' : 'archive';
      const archiveBulkBtn = makeButton(this.view === 'archived' ? 'Unarchive' : 'Archive', 'h3cl-btn', () =>
        this.runBulk(ids, archiveAction, {
          button: archiveBulkBtn,
          busyLabel: archiveAction === 'unarchive' ? 'Unarchiving…' : 'Archiving…',
        }));
      const trashBulkBtn = makeButton('Move to Trash', 'h3cl-btn h3cl-btn-danger', () =>
        this.runBulk(ids, 'trash', {button: trashBulkBtn, busyLabel: 'Moving…'}));
      actions.append(
        makeButton('Export dataset', 'h3cl-btn', () => {
          this.openDatasetExport({
            mode: ids.length === 1 ? 'project' : 'corpus',
            projectIds: ids,
          });
        }),
        moveSelect,
        archiveBulkBtn,
        trashBulkBtn,
      );
    }
    actions.append(makeButton('Clear', 'h3cl-btn h3cl-btn-quiet', () => {
      if (this.mutationLock.busy) return;
      this.selected.clear();
      this.renderList();
      this.renderBulkBar();
    }));

    this.bulkBar.append(el('span', 'h3cl-bulk-count', `${count} selected`), actions);
    this._syncMutationControls();
  }

  openDatasetExport({mode = 'corpus', projectIds = null, folder = null} = {}) {
    if (!this.datasetExportDialog) this.datasetExportDialog = new DatasetExportDialog();
    const isFolder = mode === 'folder' && Boolean(folder);
    const ids = Array.isArray(projectIds) ? projectIds.filter(Boolean) : [];
    if (!isFolder && !ids.length) return null;

    let label = '';
    if (isFolder) {
      label = `Folder: ${folder}`;
    } else if (ids.length === 1) {
      const match = this.projects.find((p) => p.id === ids[0]);
      label = match ? displayTitleOf(match) : ids[0];
    } else {
      label = `${ids.length} selected projects`;
    }

    return this.datasetExportDialog.open({
      mode: isFolder ? 'folder' : (ids.length === 1 ? 'project' : 'corpus'),
      label,
      onExport: async (payload) => {
        if (isFolder) {
          return this.post('/h3c/datasets/export', {...payload, folder});
        }
        if (ids.length === 1) {
          return this.post(`/h3c/projects/${encodeURIComponent(ids[0])}/export-dataset`, payload);
        }
        return this.post('/h3c/datasets/export', {...payload, project_ids: ids});
      },
      onSuccess: (res) => {
        const count = res?.sample_count ?? 0;
        const dest = res?.output_dir ?? '';
        this.showStatus(
          dest
            ? `Exported ${count} ${count === 1 ? 'sample' : 'samples'} to ${dest}.`
            : `Exported ${count} ${count === 1 ? 'sample' : 'samples'}.`,
        );
      },
    });
  }

  async openRow(project, {button = null} = {}) {
    if (!project || !this.canOpen()) return;
    if (this.view === 'trash' || project.trashed_at != null) return;
    const sessionSeq = this._sessionSeq;
    return runAsyncAction({button, lock: this.mutationLock}, async () => {
      this._clearMutationErrorStatus();
      try {
        await this.adapter.openProject?.(project);
        if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        if (this.isOpen) this.close();
      } catch (error) {
        if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        this.showStatus(error, true, {
          onRetry: () => {
            const current = this.projects.find((p) => p.id === project.id);
            if (!current || this.view === 'trash' || current.trashed_at != null || !this.canOpen()) {
              this.clearStatus();
              return;
            }
            return this.openRow(current);
          },
        });
      }
    });
  }

  async togglePin(project, {button = null} = {}) {
    const sessionSeq = this._sessionSeq;
    return runAsyncAction({button, lock: this.mutationLock}, async () => {
      this._clearMutationErrorStatus();
      const nextPinned = !project.pinned;
      project.pinned = nextPinned;
      this.renderList();
      try {
        await this.postMeta(project.id, {pinned: nextPinned});
        if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        this.adapter.onMutated?.();
        await this.refresh();
      } catch (error) {
        project.pinned = !nextPinned;
        if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        this.renderList();
        this.showStatus(error, true);
      }
    });
  }

  async commitRename(project, rawValue, {button = null} = {}) {
    if (this.mutationLock.busy) return;
    const trimmed = String(rawValue ?? '').trim();
    if (!trimmed || trimmed === displayTitleOf(project)) {
      this.renamingId = null;
      this.renderList();
      return;
    }
    const sessionSeq = this._sessionSeq;
    return runAsyncAction({button, busyLabel: button ? 'Saving…' : null, lock: this.mutationLock}, async () => {
      this._clearMutationErrorStatus();
      try {
        const result = await this.postMeta(project.id, {title: trimmed});
        if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        this.renamingId = null;
        const currentId = this.adapter.currentId?.() ?? null;
        if (currentId && project.id === currentId) {
          await this.adapter.onCurrentRenamed?.(trimmed, result?.project ?? result ?? null);
          if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        }
        this.adapter.onMutated?.();
        await this.refresh();
      } catch (error) {
        if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        this.renamingId = null;
        this.renderList();
        this.showStatus(error, true);
      }
    });
  }

  async moveProject(id, folder, {button = null} = {}) {
    const sessionSeq = this._sessionSeq;
    return runAsyncAction({button, busyLabel: button ? 'Moving…' : null, lock: this.mutationLock}, async () => {
      this._clearMutationErrorStatus();
      try {
        await this.postMeta(id, {folder});
        if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        this.adapter.onMutated?.();
        await this.refresh();
      } catch (error) {
        if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        this.showStatus(error, true);
      }
    });
  }

  async setArchived(id, archived, {button = null} = {}) {
    if (this.mutationLock.busy) return;
    const restoreFocus = this._isFocusInActiveMenu();
    const trigger = this._activeMenuContext?.trigger ?? null;
    const sessionSeq = this._sessionSeq;
    if (this.menuOpenId || this._activeMenuContext) {
      this._closeMenu({restoreFocus});
    }
    let succeeded = false;
    const result = await runAsyncAction({
      button: trigger ?? button,
      lock: this.mutationLock,
    }, async () => {
      this._clearMutationErrorStatus();
      try {
        await this.postMeta(id, {archived});
        if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        this.adapter.onMutated?.();
        await this.refresh();
        if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        succeeded = true;
      } catch (error) {
        if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        this.showStatus(error, true);
      }
    });
    if (
      restoreFocus
      && succeeded
      && this._isActiveSession(sessionSeq)
      && typeof document !== 'undefined'
      && (document.activeElement == null || document.activeElement === document.body || document.activeElement === this.dialog)
    ) {
      (this._findMoreButton(id) ?? this.searchInput)?.focus?.();
    }
    return result;
  }

  async exportProjectArchive(project, {includeArchivedTakes = false, button = null} = {}) {
    if (!project?.id || this.mutationLock.busy) return;
    const restoreFocus = this._isFocusInActiveMenu();
    const trigger = this._activeMenuContext?.trigger ?? null;
    const sessionSeq = this._sessionSeq;
    if (this.menuOpenId || this._activeMenuContext) {
      this._closeMenu({restoreFocus});
    }
    const result = await runAsyncAction({
      button: trigger ?? button,
      lock: this.mutationLock,
    }, async () => {
      this._clearMutationErrorStatus();
      try {
        if (typeof this.adapter.exportArchive === 'function') {
          await this.adapter.exportArchive(project, {includeArchivedTakes});
        } else {
          const qs = `include_archived_takes=${includeArchivedTakes ? '1' : '0'}`;
          const url = `/h3c/projects/${encodeURIComponent(project.id)}/export-archive?${qs}`;
          const link = Object.assign(document.createElement('a'), {
            href: url,
            download: `${project.sequence || project.id}.h3c-archive.zip`,
          });
          document.body.append(link);
          link.click();
          link.remove();
        }
        if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        this.showStatus(`Exported archive for “${displayTitleOf(project)}”.`, false);
      } catch (error) {
        if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        this.showStatus(error, true);
      }
    });
    if (
      restoreFocus
      && this._isActiveSession(sessionSeq)
      && typeof document !== 'undefined'
      && (document.activeElement == null || document.activeElement === document.body || document.activeElement === this.dialog)
    ) {
      (this._findMoreButton(project.id) ?? this.searchInput)?.focus?.();
    }
    return result;
  }

  async duplicateProject(id, {button = null} = {}) {
    if (this.mutationLock.busy) return;
    const restoreFocus = this._isFocusInActiveMenu();
    const trigger = this._activeMenuContext?.trigger ?? null;
    const sessionSeq = this._sessionSeq;
    if (this.menuOpenId || this._activeMenuContext) {
      this._closeMenu({restoreFocus});
    }
    let succeeded = false;
    const result = await runAsyncAction({
      button: trigger ?? button,
      lock: this.mutationLock,
    }, async () => {
      this._clearMutationErrorStatus();
      try {
        await this.post(`/h3c/library/projects/${encodeURIComponent(id)}/duplicate`, {});
        if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        this.adapter.onMutated?.();
        await this.refresh();
        if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        succeeded = true;
      } catch (error) {
        if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        this.showStatus(error, true);
      }
    });
    if (
      restoreFocus
      && succeeded
      && this._isActiveSession(sessionSeq)
      && typeof document !== 'undefined'
      && (document.activeElement == null || document.activeElement === document.body || document.activeElement === this.dialog)
    ) {
      (this._findMoreButton(id) ?? this.searchInput)?.focus?.();
    }
    return result;
  }

  async trashProject(id, {button = null} = {}) {
    if (this.mutationLock.busy) return;
    const restoreFocus = this._isFocusInActiveMenu();
    const trigger = this._activeMenuContext?.trigger ?? null;
    const sessionSeq = this._sessionSeq;
    if (this.menuOpenId || this._activeMenuContext) {
      this._closeMenu({restoreFocus});
    }
    let succeeded = false;
    const result = await runAsyncAction({
      button: trigger ?? button,
      lock: this.mutationLock,
    }, async () => {
      this._clearMutationErrorStatus();
      const currentId = this.adapter.currentId?.() ?? null;
      if (currentId && id === currentId) {
        const busy = this.adapter.busyReason?.('delete');
        if (busy) {
          this.showStatus(busy, true);
          return;
        }
      }
      try {
        await this.post(`/h3c/library/projects/${encodeURIComponent(id)}/trash`, {});
        if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        if (currentId && id === currentId) {
          await this.adapter.onCurrentRemoved?.([id], 'trash');
          if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        }
        this.selected.delete(id);
        this.adapter.onMutated?.();
        await this.refresh();
        if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        succeeded = true;
      } catch (error) {
        if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        this.showStatus(error, true);
      }
    });
    if (
      restoreFocus
      && succeeded
      && this._isActiveSession(sessionSeq)
      && typeof document !== 'undefined'
      && (document.activeElement == null || document.activeElement === document.body || document.activeElement === this.dialog)
    ) {
      (this._findMoreButton(id) ?? this.searchInput)?.focus?.();
    }
    return result;
  }

  async restoreProject(id, {button = null} = {}) {
    const sessionSeq = this._sessionSeq;
    return runAsyncAction({button, busyLabel: button ? 'Restoring…' : null, lock: this.mutationLock}, async () => {
      this._clearMutationErrorStatus();
      try {
        await this.post(`/h3c/library/projects/${encodeURIComponent(id)}/restore`, {});
        if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        this.selected.delete(id);
        this.adapter.onMutated?.();
        await this.refresh();
      } catch (error) {
        if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        this.showStatus(error, true);
      }
    });
  }

  async deleteSingle(id, deleteMedia, {button = null, useLock = true} = {}) {
    const sessionSeq = this._sessionSeq;
    const run = async () => {
      this._clearMutationErrorStatus();
      const currentId = this.adapter.currentId?.() ?? null;
      if (currentId && id === currentId) {
        const busy = this.adapter.busyReason?.('delete');
        if (busy) {
          this.showStatus(busy, true);
          return;
        }
      }
      const body = this.supportsDeleteMediaOption() ? {delete_media: Boolean(deleteMedia)} : {};
      try {
        await this.post(`/h3c/library/projects/${encodeURIComponent(id)}/delete`, body);
        if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        if (currentId && id === currentId) {
          await this.adapter.onCurrentRemoved?.([id], 'delete');
          if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        }
        this.selected.delete(id);
        this.adapter.onMutated?.();
        await this.refresh();
      } catch (error) {
        if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        this.showStatus(error, true);
      }
    };
    if (!useLock && !button) return run();
    return runAsyncAction({
      button,
      busyLabel: button ? 'Deleting…' : null,
      lock: useLock ? this.mutationLock : null,
    }, run);
  }

  async runBulk(ids, action, {folder, deleteMedia, button = null, busyLabel = null, useLock = true} = {}) {
    if (!ids.length) return;
    const sessionSeq = this._sessionSeq;
    const defaultBusyLabel = action === 'restore' ? 'Restoring…'
      : action === 'archive' ? 'Archiving…'
      : action === 'unarchive' ? 'Unarchiving…'
      : action === 'delete' ? 'Deleting…'
      : 'Moving…';
    const run = async () => {
      this._clearMutationErrorStatus();
      const currentId = this.adapter.currentId?.() ?? null;
      if ((action === 'trash' || action === 'delete') && currentId && ids.includes(currentId)) {
        const busy = this.adapter.busyReason?.('delete');
        if (busy) {
          this.showStatus(busy, true);
          return;
        }
      }
      const body = {ids, action};
      if (action === 'move') body.folder = folder ?? '';
      if (action === 'delete' && this.supportsDeleteMediaOption()) {
        body.delete_media = Boolean(deleteMedia);
      }
      try {
        const result = await this.post('/h3c/library/bulk', body);
        if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        const succeeded = Array.isArray(result.succeeded) ? result.succeeded : [];
        const failed = Array.isArray(result.failed) ? result.failed : [];
        for (const id of succeeded) this.selected.delete(id);
        if ((action === 'trash' || action === 'delete') && currentId && succeeded.includes(currentId)) {
          await this.adapter.onCurrentRemoved?.([currentId], action);
          if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        }
        if (failed.length) {
          const errors = failed.map((item) => item.error || item.id).join('; ');
          const prefix = succeeded.length ? `${succeeded.length} updated, ${failed.length} failed` : `${failed.length} failed`;
          this.showStatus(`${prefix}: ${errors}`, true);
        } else {
          this.clearStatus();
        }
        this.adapter.onMutated?.();
        await this.refresh();
      } catch (error) {
        if (this._destroyed || sessionSeq !== this._sessionSeq) return;
        this.showStatus(error, true);
      }
    };
    if (!useLock && !button) return run();
    return runAsyncAction({
      button,
      busyLabel: button ? (busyLabel ?? defaultBusyLabel) : null,
      lock: useLock ? this.mutationLock : null,
    }, run);
  }

  updateFocusStyles() {
    const rows = this._renderedRows ?? [];
    for (let i = 0; i < rows.length; i += 1) {
      rows[i].dataset.focused = String(i === this.focusedIndex);
    }
    rows[this.focusedIndex]?.scrollIntoView?.({block: 'nearest'});
  }

  onKeydown(event) {
    event.stopPropagation();
    const target = event.target;
    if (event.key === 'Escape') return;
    if ((event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey && String(event.key ?? '').toLowerCase() === 'k') {
      event.preventDefault();
      this.close();
      return;
    }

    // Do not hijack navigation keys while editing inputs or operating native selects/text controls.
    if (
      target?.classList?.contains('h3cl-rename-input')
      || target?.classList?.contains('h3cl-folder-input')
      || target?.classList?.contains('h3cl-cast-input')
      || target?.classList?.contains('h3cl-cast-textarea')
    ) {
      return;
    }
    const targetTag = String(target?.tagName ?? '').toUpperCase();
    if (
      targetTag === 'SELECT'
      || targetTag === 'TEXTAREA'
      || (targetTag === 'INPUT' && target.type !== 'search' && target.type !== 'checkbox')
    ) {
      return;
    }

    if (this.mode === 'cast') {
      if (event.key === 'Enter' && target === this.searchInput && this.searchTimer) {
        event.preventDefault();
        clearTimeout(this.searchTimer);
        this.searchTimer = null;
        this.refresh();
      }
      return;
    }

    if (event.key === 'ArrowDown') {
      if (!this.projects.length) return;
      event.preventDefault();
      this.focusedIndex = Math.min(this.projects.length - 1, this.focusedIndex + 1);
      this.updateFocusStyles();
      return;
    }
    if (event.key === 'ArrowUp') {
      if (!this.projects.length) return;
      event.preventDefault();
      this.focusedIndex = Math.max(0, this.focusedIndex - 1);
      this.updateFocusStyles();
      return;
    }
    if (event.key === 'F2') {
      if (this.mutationLock.busy) return;
      const focused = this.projects[this.focusedIndex];
      if (!focused || this.view === 'trash' || focused.trashed_at != null) return;
      event.preventDefault();
      this.renamingId = focused.id;
      this._closeMenu({restoreFocus: false});
      this.moveOpenId = null;
      this.renderList();
      return;
    }
    if (event.key === 'Enter') {
      const tag = target?.tagName;
      if (tag === 'BUTTON' || tag === 'SELECT' || tag === 'SUMMARY' || (tag === 'INPUT' && target.type === 'checkbox')) return;
      if (target === this.searchInput && this.searchTimer) {
        event.preventDefault();
        clearTimeout(this.searchTimer);
        this.searchTimer = null;
        this.refresh();
        return;
      }
      if (this.mutationLock.busy) return;
      const focused = this.projects[this.focusedIndex];
      if (!focused || !this.canOpen() || this.view === 'trash' || focused.trashed_at != null) return;
      event.preventDefault();
      this.openRow(focused);
    }
  }
}
