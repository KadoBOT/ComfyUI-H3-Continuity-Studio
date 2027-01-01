import {ReferencePreparationPanel} from './h3c_reference_preparation.mjs?v=8aa9766feca9';
// The Studio's Cast page: a pure Entity Registry of characters, places and props, their reference pictures,
// looks over time, voice clips, and pinned frames. Cast edits update the registry without rewriting clip prompts.
import * as model from './h3c_timeline_model.mjs?v=33d89464bb8e';
import * as tracks from './h3c_tracks.mjs?v=b260649e5924';
import { fillPicturePicker, openImageLightbox, referenceChip } from './h3c_reference_pictures.mjs?v=71e417e74265';
import { LONG_CLIP_SECONDS, dropVoiceClip, freeVoiceSlot, setVoiceClip, voiceClipOf } from './h3c_voices.mjs?v=5bec828d677b';
import { drawsSame, ensureFocusStyle, setAccessibleLabel, setText } from './h3c_dom.mjs?v=59dbfd6fe908';
import { ensureThemeStyle } from './h3c_theme.mjs?v=51de5e61ad5a';
import { createModalFocusManager } from './h3c_focus_trap.mjs?v=b350e23a78be';
import { decorateIcon, icon } from './h3c_icons.mjs?v=614983894ecd';
import { formatCastChanges } from './h3c_story_client.mjs?v=db42e5830af3';
import { formatUserError } from './h3c_copy.mjs?v=9c6375399648';
import {
  castAssetMediaUrl,
  fetchCastAssets,
  formatCastAssetMediaSummary,
  formatImportSummary,
  importCastAssets,
  saveCastAsset,
} from './h3c_cast_library.mjs?v=3a780bfeb970';

const EMPTY_CAST = 'Cast holds characters, places, and props with their reference pictures, looks, voice clips, and pinned frames.';
const STALE = 'The Timeline changed while Cast was updating; try again.';
const STYLE_SAVED = 'Saved. New Story writes use this style; existing clip prompts stay unchanged.';
const VOICE_SAVED = 'Saved. New Story writes use this voice; existing clip prompts stay unchanged.';
const SAVE_TITLE = 'Save in Cast; existing clip prompts stay unchanged';
const LONG_CLIP = 'H3 hears the whole voice recording in every clip it’s sent to, so a shorter sample costs less memory and time.';
const KINDS = ['character', 'place', 'prop'];
const LOOK_COLORS = ['#3d5f8f', '#6b4f8f', '#3f7a5d', '#8f5f3d', '#8f3d62', '#5d7a3f', '#3d7a7a', '#7a3d3d'];
const STYLE_ID = 'h3cc-style';
const CSS = `
.h3cc-cast { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.h3cc-cast [hidden] { display: none !important; }
.h3cc-fieldset { display: flex; flex-direction: column; gap: 8px; min-width: 0; margin: 0; padding: 0; border: 0; }
.h3cc-note, .h3cc-intro { margin: 0; }
.h3cc-list { display: flex; flex-direction: column; gap: 4px; }
.h3ct-button.h3cc-row { display: grid; grid-template-columns: 36px minmax(0, 1fr); column-gap: 8px; align-items: center;
  width: 100%; padding: 4px 8px 4px 4px; text-align: left; white-space: normal; }
.h3cc-row[aria-pressed="true"] { background: var(--h3b-pressed); border-color: var(--h3b-pressed-line); }
.h3cc-thumb, .h3cc-mark { grid-row: 1 / span 2; width: 36px; height: 36px; border-radius: 4px; }
.h3cc-thumb { object-fit: cover; background: var(--h3c-surface-low); }
.h3cc-mark { display: inline-flex; align-items: center; justify-content: center; background: var(--h3c-border-subtle); color: var(--h3b-muted); }
.h3cc-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 600; }
.h3cc-meta { display: flex; flex-wrap: wrap; gap: 0 10px; min-width: 0; font-size: 12px; color: var(--h3b-muted); }
.h3cc-detail { display: flex; flex-direction: column; gap: 8px; padding: 8px; border: 1px solid var(--h3c-border); border-radius: var(--h3c-control-radius);
  background: rgba(0, 0, 0, .15); }
.h3cc-library-picker { display: flex; flex-direction: column; gap: 8px; padding: 8px; border: 1px solid var(--h3c-border-strong, var(--h3c-border));
  border-radius: var(--h3c-control-radius); background: var(--h3c-surface-low, rgba(0, 0, 0, .2)); }
.h3cc-library-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.h3cc-library-title { font-size: 13px; font-weight: 600; color: var(--h3c-text-strong, inherit); }
.h3cc-library-controls { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.h3cc-library-controls .h3ct-text { flex: 1 1 160px; min-width: 120px; }
.h3cc-library-list { display: flex; flex-direction: column; gap: 4px; max-height: 240px; overflow-y: auto; }
.h3cc-library-item { display: grid; grid-template-columns: auto 36px minmax(0, 1fr); gap: 8px; align-items: center;
  padding: 6px 8px; border: 1px solid var(--h3c-border); border-radius: var(--h3c-control-radius);
  background: var(--h3c-surface-recessed, rgba(0, 0, 0, .18)); cursor: pointer; }
.h3cc-library-item.is-selected { border-color: var(--h3b-accent); background: var(--h3b-pressed); }
.h3cc-library-thumb { width: 36px; height: 36px; border-radius: 4px; object-fit: cover; background: var(--h3c-surface-low); }
.h3cc-library-item .h3cc-mark { grid-row: auto; }
.h3cc-library-info { min-width: 0; display: flex; flex-direction: column; gap: 2px; }
.h3cc-library-name-row { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.h3cc-library-kind { font-size: 11px; padding: 1px 6px; border-radius: 999px; border: 1px solid var(--h3c-border); color: var(--h3b-muted); text-transform: capitalize; }
.h3cc-library-desc { font-size: 12px; color: var(--h3b-muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.h3cc-library-tags { display: flex; flex-wrap: wrap; gap: 4px; }
.h3cc-library-tag { font-size: 11px; padding: 0 5px; border-radius: 4px; background: var(--h3c-surface-elevated, rgba(255,255,255,.06)); color: var(--h3b-muted); }
.h3cc-library-empty { margin: 0; padding: 12px 6px; text-align: center; font-size: 12px; color: var(--h3b-muted); }
.h3cc-library-error { display: flex; flex-direction: column; align-items: center; gap: 8px; padding: 10px 8px;
  border: 1px solid var(--h3c-danger-surface-border); border-radius: var(--h3c-control-radius);
  background: var(--h3c-danger-surface); color: var(--h3c-danger-text); text-align: center; font-size: 12px; }
.h3cc-library-error-msg { margin: 0; }
.h3cc-library-foot { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.h3cc-fields, .h3cc-pictures, .h3cc-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; min-width: 0; }
.h3cc-field { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.h3cc-fields .h3cc-field:first-child { flex: 1 1 180px; }
.h3cc-picture { position: relative; display: inline-flex; width: 64px; height: 64px; flex: 0 0 64px; border-radius: var(--h3c-control-radius); }
.h3cc-pic-open,
.h3cx-studio .h3cc-pic-open { position: relative; display: block; width: 64px; height: 64px; min-width: 64px; min-height: 64px; padding: 0 !important;
  border: 1px solid var(--h3c-border); border-radius: var(--h3c-control-radius); background: var(--h3c-surface-low); color: var(--h3c-text); overflow: hidden; cursor: zoom-in;
  transition: border-color 120ms ease; }
.h3cc-picture.no-image .h3cc-pic-open,
.h3cx-studio .h3cc-picture.no-image .h3cc-pic-open { cursor: pointer; }
.h3cc-picture.missing .h3cc-pic-open { border-color: var(--h3c-danger-surface-border); }
.h3cc-picture:hover .h3cc-pic-open, .h3cc-picture:focus-within .h3cc-pic-open { border-color: var(--h3c-state-active-border); }
.h3cc-pic-open:focus-visible { outline: var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset); }
.h3cc-pic-img { display: block; width: 100%; height: 100%; object-fit: cover; background: var(--h3c-bg); }
.h3cc-pic-fallback { display: flex; flex-direction: column; align-items: center; justify-content: center; width: 100%; height: 100%;
  background: var(--h3c-surface-low); color: var(--h3c-icon-muted); padding-bottom: 12px; box-sizing: border-box; }
.h3cc-pic-fallback svg { width: 18px; height: 18px; }
.h3cc-pic-scrim { position: absolute; inset: auto 0 0 0; padding: 10px 4px 3px;
  background: linear-gradient(to top, rgba(10, 12, 17, .92) 0%, rgba(10, 12, 17, .55) 60%, transparent 100%); pointer-events: none; }
.h3cc-pic-label { display: block; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10px; line-height: 1.15;
  color: var(--h3c-text-strong); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; text-align: left; }
.h3cc-picture.missing .h3cc-pic-label { color: var(--h3c-danger-text); }
.h3cc-pic-actions { position: absolute; top: 3px; right: 3px; z-index: 2; display: inline-flex; gap: 3px;
  opacity: 0; pointer-events: none; transition: opacity 120ms ease; }
.h3cc-picture:hover .h3cc-pic-actions, .h3cc-picture:focus-within .h3cc-pic-actions { opacity: 1; pointer-events: auto; }
.h3cc-pic-act,
.h3cx-studio .h3cc-pic-actions .h3cc-pic-act.h3ci-button:not([role=tab]):has(>.h3ci-sr) {
  width: 20px; height: 20px; min-width: 20px; min-height: 20px; padding: 0 !important; margin: 0;
  display: inline-flex; align-items: center; justify-content: center; border-radius: 50%;
  border: 1px solid rgba(255, 255, 255, .2); background: var(--h3c-overlay-scrim); color: var(--h3c-text); cursor: pointer;
  transition: background-color 120ms ease, border-color 120ms ease, color 120ms ease;
}
.h3cc-pic-act svg,
.h3cx-studio .h3cc-pic-actions .h3cc-pic-act.h3ci-button svg { width: 11px; height: 11px; flex: 0 0 11px; }
.h3cc-pic-act:hover:not(:disabled),
.h3cx-studio .h3cc-pic-actions .h3cc-pic-act.h3ci-button:not([role=tab]):has(>.h3ci-sr):hover:not(:disabled) { background: var(--h3b-accent); border-color: var(--h3b-accent-hover-line); color: var(--h3c-text-on-accent); }
.h3cc-pic-act.is-danger:hover:not(:disabled),
.h3cx-studio .h3cc-pic-actions .h3cc-pic-act.is-danger.h3ci-button:not([role=tab]):has(>.h3ci-sr):hover:not(:disabled) { background: var(--h3c-danger); border-color: var(--h3c-danger-border); color: var(--h3c-text-on-accent); }
.h3cc-pic-add,
.h3cx-studio .h3cc-pictures .h3cc-pic-add.h3ci-button:not([role=tab]):has(>.h3ci-sr) {
  width: 64px; height: 64px; min-width: 64px; min-height: 64px; padding: 0 !important; flex: 0 0 64px;
  display: inline-flex; align-items: center; justify-content: center; border-radius: var(--h3c-control-radius);
  border: 1px dashed var(--h3b-line); background: var(--h3c-surface-low); color: var(--h3c-text-subtle); cursor: pointer;
  transition: border-color 120ms ease, background-color 120ms ease, color 120ms ease;
}
.h3cc-pic-add:hover:not(:disabled),
.h3cx-studio .h3cc-pictures .h3cc-pic-add.h3ci-button:not([role=tab]):has(>.h3ci-sr):hover:not(:disabled) { border-style: solid; border-color: var(--h3c-state-active-border); background: var(--h3c-surface-elevated); color: var(--h3c-text); }
.h3cc-pic-add svg,
.h3cx-studio .h3cc-pictures .h3cc-pic-add.h3ci-button svg { width: 18px; height: 18px; flex: 0 0 18px; }
.h3cc-strip { display: flex; flex-wrap: wrap; gap: 3px; }
.h3ct-button.h3cc-cell { flex: 1 0 26px; max-width: 64px; height: 26px; padding: 0 2px; font-size: 11px; text-align: center; }
.h3ct-button.h3cc-cell.empty { background: transparent; border-style: dashed; color: var(--h3b-muted); }
.h3cc-cell.selected { outline: var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset); }
.h3cc-look { display: flex; flex-direction: column; gap: 4px; padding: 6px; border: 1px solid var(--h3c-border); border-radius: 4px; }
.h3cc-chips { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; min-width: 0; margin-bottom: 6px; }
.h3cc-chips:empty { display: none; }
.h3cc-chip.unlinked { display: inline-flex; align-items: center; gap: 6px; max-width: 100%; padding: 2px 3px 2px 8px;
  border: 1px dashed var(--h3c-border-control); border-radius: var(--h3c-control-radius); background: var(--h3c-surface-low); color: var(--h3c-text); font-size: 12px; }
.h3cc-chip.scheduled, .h3cc-chip.linked { position: relative; display: inline-flex; width: 56px; height: 56px; flex: 0 0 56px; border-radius: var(--h3c-control-radius); }
.h3cc-tile-open,
.h3cx-studio .h3cc-tile-open {
  position: relative; display: block; width: 56px; height: 56px; min-width: 56px; min-height: 56px; padding: 0 !important; margin: 0;
  border: 1px solid var(--h3c-border); border-radius: var(--h3c-control-radius); background: var(--h3c-surface-low); color: var(--h3c-text); overflow: hidden; cursor: zoom-in;
  transition: border-color 120ms ease, box-shadow 120ms ease;
}
.h3cc-chip.no-image .h3cc-tile-open,
.h3cx-studio .h3cc-chip.no-image .h3cc-tile-open { cursor: pointer; }
.h3cc-chip.is-place .h3cc-tile-open { border-color: var(--h3b-accent); box-shadow: inset 0 0 0 1px rgba(61, 107, 184, .65); }
.h3cc-chip:hover .h3cc-tile-open,
.h3cc-chip:focus-within .h3cc-tile-open,
.h3cc-chip.is-place:hover .h3cc-tile-open,
.h3cc-chip.is-place:focus-within .h3cc-tile-open { border-color: var(--h3b-accent-hover-line); }
.h3cc-tile-open:focus-visible { outline: var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset); }
.h3cc-tile-img { display: block; width: 100%; height: 100%; object-fit: cover; background: var(--h3c-bg); }
.h3cc-tile-fallback { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 1px;
  width: 100%; height: 100%; padding-bottom: 12px; box-sizing: border-box; background: var(--h3c-surface-low); color: var(--h3c-text-muted); }
.h3cc-tile-fallback svg { width: 13px; height: 13px; opacity: .65; }
.h3cc-tile-monogram { font-size: 12px; font-weight: 700; letter-spacing: .04em; color: var(--h3c-text); line-height: 1; }
.h3cc-tile-scrim { position: absolute; inset: auto 0 0 0; padding: 10px 4px 3px;
  background: linear-gradient(to top, rgba(10, 12, 17, .92) 0%, rgba(10, 12, 17, .55) 60%, transparent 100%); pointer-events: none; }
.h3cc-tile-scrim .h3cc-chip-text { display: block; font-size: 10px; font-weight: 500; line-height: 1.15; color: var(--h3c-text-strong);
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; text-align: left; }
.h3cc-tile-place-badge { position: absolute; left: 3px; bottom: 16px; z-index: 1; width: 15px; height: 15px; border-radius: 4px;
  display: inline-flex; align-items: center; justify-content: center; background: var(--h3b-accent); color: var(--h3c-text-on-accent);
  border: 1px solid rgba(255, 255, 255, .24); pointer-events: none; }
.h3cc-tile-place-badge svg { width: 10px; height: 10px; stroke-width: 2; }
.h3cc-chip.scheduled .h3cc-tile-remove,
.h3cx-studio .h3cc-chip.scheduled .h3cc-tile-remove.h3ci-button:not([role=tab]):has(>.h3ci-sr) {
  position: absolute; top: 3px; right: 3px; z-index: 2;
  width: 18px; height: 18px; min-width: 18px; min-height: 18px; padding: 0 !important; margin: 0;
  display: inline-flex; align-items: center; justify-content: center; border-radius: 50%;
  border: 1px solid rgba(255, 255, 255, .22); background: var(--h3c-overlay-scrim); color: var(--h3c-text);
  opacity: 0; pointer-events: none; cursor: pointer;
  transition: opacity 120ms ease, background-color 120ms ease, border-color 120ms ease, color 120ms ease;
}
.h3cc-chip.scheduled .h3cc-tile-remove svg,
.h3cx-studio .h3cc-chip.scheduled .h3cc-tile-remove.h3ci-button svg { width: 10px; height: 10px; flex: 0 0 10px; stroke-width: 2.2; }
.h3cc-chip.scheduled:hover .h3cc-tile-remove,
.h3cc-chip.scheduled:focus-within .h3cc-tile-remove,
.h3cx-studio .h3cc-chip.scheduled:hover .h3cc-tile-remove.h3ci-button:not([role=tab]):has(>.h3ci-sr),
.h3cx-studio .h3cc-chip.scheduled:focus-within .h3cc-tile-remove.h3ci-button:not([role=tab]):has(>.h3ci-sr) { opacity: 1; pointer-events: auto; }
.h3cc-chip.scheduled .h3cc-tile-remove:hover:not(:disabled),
.h3cx-studio .h3cc-chip.scheduled .h3cc-tile-remove.h3ci-button:not([role=tab]):has(>.h3ci-sr):hover:not(:disabled) {
  background: var(--h3c-danger); border-color: var(--h3c-danger-border); color: var(--h3c-text-on-accent);
}
.h3cc-chip.scheduled .h3cc-tile-remove:focus-visible { outline: var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset); }
.h3cc-tile-add,
.h3cx-studio .h3cc-chips .h3cc-tile-add.h3ci-button:not([role=tab]):has(>.h3ci-sr) {
  width: 56px; height: 56px; min-width: 56px; min-height: 56px; flex: 0 0 56px; padding: 0 !important; margin: 0;
  display: inline-flex; align-items: center; justify-content: center; border-radius: var(--h3c-control-radius);
  border: 1px dashed var(--h3b-line); background: var(--h3c-surface-low); color: var(--h3c-text-muted); cursor: pointer;
  transition: border-color 120ms ease, background-color 120ms ease, color 120ms ease;
}
.h3cc-tile-add:hover:not(:disabled),
.h3cc-tile-add[aria-expanded="true"],
.h3cx-studio .h3cc-chips .h3cc-tile-add.h3ci-button:not([role=tab]):has(>.h3ci-sr):hover:not(:disabled),
.h3cx-studio .h3cc-chips .h3cc-tile-add.h3ci-button:not([role=tab]):has(>.h3ci-sr)[aria-expanded="true"] {
  border-style: solid; border-color: var(--h3c-state-active-border); background: var(--h3c-surface-elevated); color: var(--h3c-text-strong);
}
.h3cc-tile-add:focus-visible { outline: var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset); }
.h3cc-tile-add svg,
.h3cx-studio .h3cc-chips .h3cc-tile-add.h3ci-button svg { width: 18px; height: 18px; flex: 0 0 18px; }
.h3cc-chip-field { display: flex; align-items: center; gap: 6px; flex-basis: 100%; min-width: 0; margin-top: 2px; }
.h3cc-place-wrap { position: relative; display: inline-flex; align-items: center; max-width: 100%; min-width: 0; }
.h3cc-place-btn,
.h3cx-studio .h3cc-place-btn {
  display: inline-flex; align-items: center; gap: 6px; max-width: 100%; min-width: 0; height: 28px; min-height: 28px;
  padding: 2px 8px 2px 3px !important; border: 1px solid var(--h3c-border); border-radius: var(--h3c-control-radius); background: var(--h3c-surface-low); color: var(--h3c-text);
  font: 500 12px/1.2 system-ui, sans-serif; cursor: pointer; transition: border-color 120ms ease, background-color 120ms ease;
}
.h3cc-place-wrap.has-place .h3cc-place-btn,
.h3cx-studio .h3cc-place-wrap.has-place .h3cc-place-btn { padding-right: 24px !important; border-color: var(--h3b-pressed-line); background: var(--h3c-surface-elevated); }
.h3cc-place-btn:hover:not(:disabled),
.h3cc-place-btn[aria-expanded="true"],
.h3cx-studio .h3cc-place-wrap .h3cc-place-btn:hover:not(:disabled),
.h3cx-studio .h3cc-place-wrap .h3cc-place-btn[aria-expanded="true"],
.h3cx-studio .h3cc-place-wrap.has-place .h3cc-place-btn:hover:not(:disabled),
.h3cx-studio .h3cc-place-wrap.has-place .h3cc-place-btn[aria-expanded="true"] { border-color: var(--h3c-state-active-border); background: var(--h3c-surface-hover); }
.h3cc-place-btn:focus-visible { outline: var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset); }
.h3cc-place-thumb { flex: none; width: 20px; height: 20px; border-radius: 4px; overflow: hidden; display: inline-flex;
  align-items: center; justify-content: center; background: var(--h3c-surface-hover); color: var(--h3c-text-muted); border: 1px solid var(--h3c-border); }
.h3cc-place-wrap.has-place .h3cc-place-thumb { border-color: var(--h3b-accent); color: var(--h3c-accent-text); }
.h3cc-place-thumb img { display: block; width: 100%; height: 100%; object-fit: cover; }
.h3cc-place-thumb svg { width: 12px; height: 12px; }
.h3cc-place-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.h3cc-place-wrap:not(.has-place) .h3cc-place-name { color: var(--h3c-text-muted); font-weight: 400; }
.h3cc-place-chevron { flex: none; display: inline-flex; color: var(--h3c-icon-muted); }
.h3cc-place-chevron svg { width: 12px; height: 12px; }
.h3cc-place-clear,
.h3cx-studio .h3cc-place-wrap .h3cc-place-clear.h3ci-button:not([role=tab]):has(>.h3ci-sr) {
  position: absolute; right: 4px; top: 50%; transform: translateY(-50%); z-index: 2;
  width: 18px; height: 18px; min-width: 18px; min-height: 18px; padding: 0 !important; margin: 0;
  display: inline-flex; align-items: center; justify-content: center; border-radius: 50%;
  border: 1px solid transparent; background: var(--h3c-overlay-scrim); color: var(--h3b-muted);
  opacity: 0; pointer-events: none; cursor: pointer; transition: opacity 120ms ease, background-color 120ms ease, color 120ms ease;
}
.h3cc-place-clear svg,
.h3cx-studio .h3cc-place-wrap .h3cc-place-clear.h3ci-button svg { width: 10px; height: 10px; flex: 0 0 10px; stroke-width: 2.2; }
.h3cc-place-wrap:hover .h3cc-place-clear,
.h3cc-place-wrap:focus-within .h3cc-place-clear,
.h3cx-studio .h3cc-place-wrap:hover .h3cc-place-clear.h3ci-button:not([role=tab]):has(>.h3ci-sr),
.h3cx-studio .h3cc-place-wrap:focus-within .h3cc-place-clear.h3ci-button:not([role=tab]):has(>.h3ci-sr) { opacity: 1; pointer-events: auto; }
.h3cc-place-clear:hover:not(:disabled),
.h3cx-studio .h3cc-place-wrap .h3cc-place-clear.h3ci-button:not([role=tab]):has(>.h3ci-sr):hover:not(:disabled) { background: var(--h3c-danger); border-color: var(--h3c-danger-border); color: var(--h3c-text-on-accent); }
.h3cc-popover { position: fixed; z-index: 10050; width: 256px; max-width: calc(100vw - 16px); max-height: min(340px, calc(100dvh - 16px));
  display: flex; flex-direction: column; gap: 6px; padding: 8px; box-sizing: border-box; overflow: hidden;
  background: var(--h3c-surface); color: var(--h3c-text); border: 1px solid var(--h3b-line); border-radius: 8px;
  box-shadow: var(--h3c-dialog-shadow); font: 12px/1.35 system-ui, sans-serif; }
.h3cc-popover-head { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
.h3cc-popover-title { font-size: 11px; font-weight: 600; color: var(--h3b-muted); text-transform: uppercase; letter-spacing: .04em; }
.h3cc-popover-clear { padding: 2px 7px; border: 1px solid var(--h3b-line); border-radius: 4px; background: var(--h3b-bg); color: var(--h3c-text);
  font: 500 11px/1.2 system-ui, sans-serif; cursor: pointer; }
.h3cc-popover-clear:hover { background: var(--h3b-hover); border-color: var(--h3c-state-active-border); color: var(--h3c-text-on-accent); }
.h3cc-popover-clear[aria-pressed="true"] { background: var(--h3b-pressed); border-color: var(--h3b-pressed-line); color: var(--h3c-accent-text); }
.h3cc-popover-search { width: 100%; box-sizing: border-box; padding: 4px 8px; border: 1px solid var(--h3c-border-control); border-radius: 5px;
  background: var(--h3c-bg); color: var(--h3c-text); font: inherit; font-size: 12px; }
.h3cc-popover-search:focus { border-color: var(--h3c-state-active-border); }
.h3cc-popover-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 6px; overflow-y: auto; max-height: 240px; padding: 1px; }
.h3cc-popover-item { position: relative; display: flex; flex-direction: column; gap: 3px; min-width: 0; padding: 3px;
  border: 1px solid var(--h3c-border); border-radius: var(--h3c-control-radius); background: var(--h3c-bg); color: var(--h3c-text); font: inherit; cursor: pointer; text-align: left;
  transition: border-color 120ms ease, background-color 120ms ease; }
.h3cc-popover-item:hover { border-color: var(--h3c-state-active-border); background: var(--h3c-surface-elevated); }
.h3cc-popover-item.is-attached { border-color: var(--h3b-accent); background: var(--h3b-pressed); }
.h3cc-popover-item:focus-visible { outline: var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset); }
.h3cc-popover-thumb { position: relative; width: 100%; aspect-ratio: 1 / 1; border-radius: 4px; overflow: hidden; background: var(--h3c-surface-low); }
.h3cc-popover-thumb img { display: block; width: 100%; height: 100%; object-fit: cover; }
.h3cc-popover-check { position: absolute; top: 3px; right: 3px; width: 16px; height: 16px; border-radius: 50%;
  display: inline-flex; align-items: center; justify-content: center; background: var(--h3b-accent); color: var(--h3c-text-on-accent);
  border: 1px solid rgba(255, 255, 255, .28); pointer-events: none; }
.h3cc-popover-check svg { width: 10px; height: 10px; stroke-width: 2.4; }
.h3cc-popover-name { font-size: 10px; line-height: 1.2; color: var(--h3c-text); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.h3cc-popover-empty { display: flex; flex-direction: column; align-items: flex-start; gap: 6px; padding: 8px 4px; color: var(--h3b-muted); font-size: 12px; }
@media (pointer: coarse) {
  .h3cc-chip.scheduled .h3cc-tile-remove,
  .h3cx-studio .h3cc-chip.scheduled .h3cc-tile-remove.h3ci-button:not([role=tab]):has(>.h3ci-sr),
  .h3cc-picture .h3cc-pic-actions,
  .h3cc-place-wrap.has-place .h3cc-place-clear,
  .h3cx-studio .h3cc-place-wrap.has-place .h3cc-place-clear.h3ci-button:not([role=tab]):has(>.h3ci-sr) { opacity: 1; pointer-events: auto; }
  .h3cc-chip.scheduled .h3cc-tile-remove::after { content: ''; position: absolute; inset: -6px; }
}
.h3cc-hint { align-self: center; font-size: 12px; color: var(--h3b-muted); }
.h3cc-clip { min-width: 0; overflow-wrap: anywhere; }
.h3cc-voice-clip .h3cc-hint { align-self: flex-start; }
.h3cc-ai-bar { display: flex; flex-direction: column; gap: 6px; padding: 8px 10px; border: 1px solid var(--h3c-border); border-radius: var(--h3c-control-radius); background: var(--h3c-surface-low); }
.h3cc-ai-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 4px 10px; }
.h3cc-ai-head-text { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 10px; min-width: 0; }
.h3cc-ai-title { font-size: 12px; font-weight: 600; color: var(--h3c-text); }
.h3cc-ai-sub { font-size: 11px; color: var(--h3c-text-muted); }
.h3cc-prepare-refs-link { flex: 0 0 auto; font-size: 12px; padding: 2px 8px; }
.h3cc-ai-controls { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; min-width: 0; }
.h3cc-cast .h3cc-ai-controls :is(input, select) { min-height: 28px; height: 28px; padding: 3px 8px; font-size: 13px; border-radius: 5px; }
.h3cc-ai-input { flex: 1 1 220px; min-width: 140px; }
.h3cc-ai-mode { flex: 0 1 auto; }
.h3cc-ai-status { margin: 0; font-size: 12px; color: var(--h3c-accent-text); }
.h3cc-ai-status.problem { color: var(--h3c-danger-text); }
.h3cc-field-head { display: flex; align-items: center; justify-content: space-between; gap: 6px; min-width: 0; }
.h3cc-cast .h3fa-trigger { padding: 2px 5px; min-height: 22px; line-height: 1; opacity: .85; flex: none; display: inline-flex; align-items: center; justify-content: center; }
.h3cc-cast .h3fa-trigger:hover, .h3cc-cast .h3fa-trigger[aria-expanded="true"] { opacity: 1; border-color: var(--h3c-state-active-border); }
.h3cc-cast .h3fa-trigger svg { width: 14px; height: 14px; }
.h3cc-cast .h3fa-bar { display: flex; flex-direction: column; gap: 6px; margin-top: 4px; padding: 8px 10px; border: 1px solid var(--h3c-border-strong); border-radius: var(--h3c-control-radius); background: var(--h3c-surface); }
.h3cc-cast .h3fa-row { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.h3cc-cast .h3fa-input { flex: 1 1 180px; min-width: 120px; }
.h3cc-cast .h3fa-style { flex: 0 0 auto; width: auto; }
.h3cc-cast .h3fa-proposal { width: 100%; min-width: 0; resize: vertical; }
.h3cc-cast .h3fa-status { margin: 0; font-size: 12px; color: var(--h3b-muted); }
.h3cc-cast .h3fa-error { margin: 0; font-size: 12px; color: var(--h3c-danger-text); }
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

function button(label, title, onClick, className = '') {
  const node = el('button', `h3ct-button ${className}`.trim(), label);
  node.type = 'button';
  node.title = title;
  node.addEventListener('click', (event) => {
    event.preventDefault();
    onClick();
  });
  return node;
}

function option(value, label) {
  const node = el('option', null, label);
  node.value = value;
  return node;
}

function field(label, control) {
  const node = el('label', 'h3cc-field');
  node.append(el('span', 'h3ct-label', label), control);
  return node;
}

const numberOf = (boxes, id) => boxes.findIndex((box) => box.id === id) + 1;
const fileKey = (file) => JSON.stringify([file.type, file.subfolder ?? '', file.filename]);
const kindIcon = (kind) => (kind === 'place' ? 'marker' : kind === 'prop' ? 'image' : 'cast');
const kindLabel = (kind) => (kind === 'place' ? 'Place' : kind === 'prop' ? 'Prop' : 'Character');
function monogramFor(name) {
  const words = String(name ?? '').trim().split(/\s+/).filter(Boolean);
  if (!words.length) return '?';
  if (words.length === 1) return words[0].slice(0, 2).toUpperCase();
  return `${words[0][0]}${words[1][0]}`.toUpperCase();
}

export function boxRanges(numbers) {
  const sorted = [...new Set(numbers)].sort((a, b) => a - b);
  const parts = [];
  for (let start = 0; start < sorted.length; start += 1) {
    let end = start;
    while (end + 1 < sorted.length && sorted[end + 1] === sorted[end] + 1) end += 1;
    parts.push(end > start ? `${sorted[start]}–${sorted[end]}` : `${sorted[start]}`);
    start = end;
  }
  return parts.join(', ');
}

function scheduledNumbers(boxes, entityId) {
  const numbers = [];
  boxes.forEach((box, index) => {
    if (box.schedule?.entities?.includes(entityId) || box.schedule?.place === entityId) numbers.push(index + 1);
  });
  return numbers;
}

export function castRows(bible, view, boxes) {
  const subjects = view?.subjects ?? [];
  return (bible?.entities ?? []).map((entity) => {
    const mine = subjects.filter((item) => item.entity === entity.id).map((item) => numberOf(boxes, item.box)).filter(Boolean);
    const numbers = [...mine, ...scheduledNumbers(boxes, entity.id)];
    return {id: entity.id, name: entity.name, kind: entity.kind, picture: entity.pictures?.[0] ?? null,
      boxes: boxRanges(numbers), looks: (entity.looks?.length ?? 0) + 1};
  });
}

export function stripCells(entity, view, boxes, trackIndex = null) {
  const subjects = (view?.subjects ?? []).filter((item) => item.entity === entity.id);
  const activeLooks = view?.in_force?.[entity.id];
  return boxes.map((box, index) => {
    const here = subjects.filter((item) => item.box === box.id);
    const scheduled = box.schedule?.entities?.includes(entity.id) || box.schedule?.place === entity.id;
    const look = here.length ? here[0].look
      : scheduled ? (activeLooks?.[index] ?? model.lookAt(entity, boxes, index, null, trackIndex)) : null;
    return {box: box.id, number: index + 1, look};
  });
}

export function chipsFor(bible, view, boxes, boxId) {
  const known = new Map((bible?.entities ?? []).map((entity) => [entity.id, entity]));
  return (view?.subjects ?? []).filter((item) => item.box === boxId).map((item) => {
    const entity = known.get(item.entity);
    if (!entity) return {label: item.label, entity: null, text: `${item.label.slice(1, -1)} · not linked`, state: 'unlinked'};
    const look = item.look > 0 ? entity.looks?.[item.look - 1] : null;
    return {label: item.label, entity: entity.id, state: 'linked',
      text: look ? `${entity.name} · from clip ${numberOf(boxes, look.from)}` : entity.name};
  });
}

export function noteFor(result) {
  const updated = Object.keys(result?.prompts ?? {}).length;
  return updated ? `Updated ${updated} ${updated === 1 ? 'clip' : 'clips'}.` : 'Saved.';
}

// `text` with each picture mention that `swaps` ({from: to}) names going to its new picture.
function swapMentions(text, swaps) {
  return text.replace(/@(image\d+)/g, (mention, name) => swaps[name] ? `@${swaps[name]}` : mention);
}

export function replacePicture(entity, from, to) {
  const rename = (names) => [...new Set(names.map((name) => name === from ? to : name))];
  const swap = (text) => swapMentions(text, {[from]: to});
  return {...structuredClone(entity), pictures: rename(entity.pictures), description: swap(entity.description),
    looks: (entity.looks ?? []).map((look) => ({...structuredClone(look), description: swap(look.description),
      ...(look.pictures ? {pictures: rename(look.pictures)} : {})}))};
}

// The entity's pictures at box `index`: those of its latest look starting at or before the box that has pictures,
// else its own. A look whose box is missing has no effect.
export function picturesAt(entity, boxes, index, trackIndex = null) {
  const ti = trackIndex?.trackIndex ?? trackIndex;
  if (ti?.enabled) {
    const target = ti.placements[index];
    if (!target) return [...entity.pictures];
    let chosen = entity.pictures, bestStart = -Infinity;
    for (const look of (entity.looks ?? [])) {
      const at = ti.indexById.get(look.from);
      if (!look.pictures?.length || at === undefined) continue;
      const p = ti.placements[at];
      if (!p || p.track !== target.track) continue;
      if (p.start <= target.start && p.start > bestStart) [chosen, bestStart] = [look.pictures, p.start];
    }
    return [...chosen];
  }
  let chosen = entity.pictures, start = -1;
  for (const look of (entity.looks ?? [])) {
    const at = boxes.findIndex((box) => box.id === look.from);
    if (look.pictures?.length && at >= 0 && start < at && at <= index) [chosen, start] = [look.pictures, at];
  }
  return [...chosen];
}

export function withLook(entity, boxId, description, boxes,
  pictures = (entity.looks ?? []).find((look) => look.from === boxId)?.pictures) {
  const order = (look) => {
    const index = boxes.findIndex((box) => box.id === look.from);
    return index < 0 ? boxes.length : index;
  };
  const look = pictures?.length ? {from: boxId, description, pictures: [...pictures]} : {from: boxId, description};
  const looks = [...(entity.looks ?? []).filter((item) => item.from !== boxId), look];
  return {...structuredClone(entity), looks: looks.sort((a, b) => order(a) - order(b))};
}

// The look from `boxId` showing `picture`, or no picture of its own when it is empty.
export function withLookPicture(entity, boxId, picture, boxes, trackIndex = null) {
  const looks = (entity.looks ?? []).map((look) => {
    const copy = structuredClone(look);
    if (look.from !== boxId) return copy;
    delete copy.pictures;
    return picture ? {...copy, pictures: [picture]} : copy;
  });
  const next = {...structuredClone(entity), looks};
  next.looks = looks.map((look) => {
    const index = boxes.findIndex((box) => box.id === look.from);
    if (index < 0) return look;
    const [before, after] = [picturesAt(entity, boxes, index, trackIndex), picturesAt(next, boxes, index, trackIndex)];
    const swaps = Object.fromEntries(before.map((name, k) => [name, after[k]]).filter(([name, to]) => to && to !== name));
    return {...look, description: swapMentions(look.description, swaps)};
  });
  return next;
}

export function withoutLook(entity, boxId) {
  return {...structuredClone(entity), looks: (entity.looks ?? []).filter((look) => look.from !== boxId)};
}

// `entity` with the pin {box, frame} last, unless it has that pin.
export function withPin(entity, boxId, frame) {
  const pins = structuredClone(entity.pins ?? []);
  if (!pins.some((pin) => pin.box === boxId && pin.frame === frame)) pins.push({box: boxId, frame});
  return {...structuredClone(entity), pins};
}

// `entity` without the first pin equal to `pin`.
export function withoutPin(entity, pin) {
  const pins = structuredClone(entity.pins ?? []);
  const at = pins.findIndex((item) => item.box === pin.box && item.frame === pin.frame);
  if (at >= 0) pins.splice(at, 1);
  return {...structuredClone(entity), pins};
}

export function mergeLinks(view, from, into) {
  const subjects = view?.subjects ?? [];
  const links = {};
  for (const item of subjects.filter((subject) => subject.entity === from)) {
    const taken = subjects.some((other) => other.box === item.box && other.entity === into);
    (links[item.box] ??= {})[item.label] = taken ? null : into;
  }
  return links;
}

const labelNumber = (label) => Number(/\d+/.exec(label)?.[0] ?? 0);

// The box's schedule, or for a box without one, its linked entities in label order with the first linked place as
// its place.
export function scheduleFor(box, bible) {
  if (box.schedule) {
    const copy = structuredClone(box.schedule);
    copy.entities = Array.isArray(copy.entities) ? copy.entities : [];
    return copy;
  }
  const known = new Map((Array.isArray(bible?.entities) ? bible.entities : []).map((entity) => [entity.id, entity]));
  const linked = Object.entries(box.cast ?? {}).sort(([a], [b]) => labelNumber(a) - labelNumber(b))
    .map(([, id]) => known.get(id)).filter(Boolean);
  return {entities: [...new Set(linked.filter((entity) => entity.kind !== 'place').map((entity) => entity.id))],
    place: linked.find((entity) => entity.kind === 'place')?.id ?? null};
}

// `schedule` without entity `id`, or with `into` in its place; no entity appears twice.
export function scheduleWithout(schedule, id, into = null) {
  const swap = (name) => (name === id ? into : name);
  const entities = Array.isArray(schedule?.entities) ? schedule.entities : [];
  return {entities: [...new Set(entities.map(swap).filter(Boolean))], place: swap(schedule?.place ?? null)};
}

// `bible` with its style's look set to the trimmed `text`, or without `style` when `text` is empty.
export function withStyle(bible, text) {
  const {style, ...rest} = structuredClone(bible);
  const look = text.trim();
  return look ? {...rest, style: {look}} : rest;
}

// `entity` with its voice set to the trimmed `text`, or without `voice` when `text` is empty.
export function withVoice(entity, text) {
  const {voice, ...rest} = structuredClone(entity);
  const value = text.trim();
  return value ? {...rest, voice: value} : rest;
}

function nextEntityNumber(bible) {
  const highest = Math.max(0, ...(bible?.entities ?? []).map((item) => Number(item.id?.slice(1)) || 0));
  return Math.max(bible?.next ?? 1, highest + 1);
}

function nextEntityName(bible, kind) {
  const base = kind === 'place' ? 'Place' : kind === 'prop' ? 'Prop' : 'Character';
  const taken = new Set((Array.isArray(bible?.entities) ? bible.entities : []).map((item) => String(item?.name ?? '').toLowerCase()));
  let n = 1;
  while (taken.has(`${base} ${n}`.toLowerCase())) n += 1;
  return `${base} ${n}`;
}

const CAST_AI_MODES = [
  ['sync', 'Sync with story & clips'],
  ['generate', 'Generate from premise'],
  ['extract', 'Extract from clips'],
];

const CAST_ASSIST_STYLES = [
  ['short', 'Short'],
  ['detailed', 'Detailed'],
  ['elaborate', 'Elaborate'],
];

class CastFieldAssist {
  constructor(page) {
    this.page = page;
    this.session = null;
    this.fields = new Map();
    this._pendingFields = null;
    this.bar = null;
    this.requestSeq = 0;
    this.selectedStyle = 'short';
  }

  canAssist() {
    const editor = this.page.editor;
    return Boolean(editor.host?.hasTextAi?.() && typeof editor.host?.assistPromptField === 'function' && !editor.readOnly?.length);
  }

  beginRender() {
    if (this.session && !this.canAssist()) this.reset();
    this._pendingFields = new Map();
  }

  // Detach live bar before drawsSame comparison so equal markup can reuse existing DOM nodes.
  stashBarForDiff() {
    if (!this.bar || !this.bar.parentNode) return null;
    const parent = this.bar.parentNode;
    this.bar.remove();
    return parent;
  }

  restoreStashedBar(parent) {
    this._pendingFields = null;
    if (parent && this.bar && this.session) parent.append(this.bar);
  }

  commitRender() {
    this.fields = this._pendingFields ?? new Map();
    this._pendingFields = null;
    if (!this.session) return;
    const live = this.fields.get(this.session.fieldId);
    if (!live) {
      this.reset();
      return;
    }
    this._mountBar(live, {focus: false});
  }

  reset() {
    if (this.session?.controller) {
      const ctrl = this.session.controller;
      this.session.controller = null;
      this.requestSeq += 1;
      ctrl.abort();
    }
    this._clearSession({restoreFocus: false});
  }

  dispose() {
    this.reset();
    this.fields.clear();
    this._pendingFields = null;
  }

  attach(wrap, anchor, input, meta) {
    if (!meta || !this.canAssist()) return null;
    const trigger = el('button', 'h3ct-button h3fa-trigger');
    trigger.type = 'button';
    trigger.dataset.key = `cast-assist:${meta.id}`;
    let lastNonEmpty = input.value.trim() !== '';
    const applyIcon = (nonEmpty) => {
      const iconName = nonEmpty ? 'sparkles' : 'wand';
      const aria = `${nonEmpty ? 'Enhance' : 'Generate'} ${meta.label} with AI`;
      decorateIcon(trigger, iconName, aria);
    };
    applyIcon(lastNonEmpty);

    const isActive = this.session?.fieldId === meta.id;
    trigger.setAttribute('aria-expanded', String(isActive));
    if (isActive && this.session.state === 'running') trigger.disabled = true;

    const entry = {
      wrap,
      input,
      button: trigger,
      meta,
      composeSubmit: null,
      composeInput: null,
      syncIcon: () => {
        const nonEmpty = input.value.trim() !== '';
        if (nonEmpty !== lastNonEmpty) {
          lastNonEmpty = nonEmpty;
          applyIcon(nonEmpty);
        }
        if (this.session?.fieldId === meta.id && this.session.state === 'compose') {
          if (entry.composeSubmit) setText(entry.composeSubmit, nonEmpty ? 'Enhance' : 'Generate');
          if (entry.composeInput) {
            entry.composeInput.placeholder = nonEmpty
              ? 'Optional direction (e.g. tighter, more vivid details)…'
              : 'Optional direction (e.g. noir mood, weathered clothes)…';
          }
        }
      },
    };
    (this._pendingFields ?? this.fields).set(meta.id, entry);

    input.addEventListener('input', () => entry.syncIcon());
    trigger.addEventListener('click', (event) => {
      event.preventDefault();
      event.stopPropagation();
      this._onTriggerClick(entry);
    });
    anchor.append(trigger);
    return trigger;
  }

  _styleSelect(label) {
    const select = el('select', 'h3ct-select h3fa-style');
    select.setAttribute('aria-label', `Writing style for ${label}`);
    for (const [value, text] of CAST_ASSIST_STYLES) select.append(option(value, text));
    select.value = this.selectedStyle;
    select.addEventListener('change', () => { this.selectedStyle = select.value; });
    return select;
  }

  _onTriggerClick(entry) {
    if (!this.canAssist()) return;
    if (this.session && this.session.fieldId === entry.meta.id) {
      if (this.session.state === 'running') return;
      this._clearSession({restoreFocus: true});
      return;
    }
    this.reset();
    this.session = {
      fieldId: entry.meta.id,
      fieldKey: entry.meta.fieldKey,
      label: entry.meta.label,
      state: 'compose',
      feedback: '',
      followUp: '',
      proposal: '',
      hasProposal: false,
      originalValue: entry.input.value,
      initialMode: entry.input.value.trim() ? 'enhance' : 'generate',
      initialFeedback: '',
      attempt: 0,
      runningKind: null,
      error: '',
      controller: null,
      requestSeq: 0,
    };
    this._mountBar(entry, {focus: true});
  }

  _removeBar() {
    if (this.bar) {
      this.bar.remove();
      this.bar = null;
    }
  }

  _clearSession({restoreFocus = false} = {}) {
    const prev = this.session;
    this.session = null;
    this._removeBar();
    if (prev) {
      const entry = this.fields.get(prev.fieldId);
      if (entry) {
        entry.button.setAttribute('aria-expanded', 'false');
        entry.button.disabled = false;
        entry.composeSubmit = null;
        entry.composeInput = null;
        if (restoreFocus) entry.input.focus?.();
      }
    }
  }

  _buildContext(meta) {
    const state = this.page.editor.state ?? {};
    const bible = state.bible ?? null;
    const entities = Array.isArray(bible?.entities) ? bible.entities : [];
    const boxes = Array.isArray(state.boxes) ? state.boxes : [];
    const selectedBox = this.page.editor.box?.() ?? boxes[0] ?? null;
    const lookIdx = meta.look ? boxes.findIndex((box) => box.id === meta.look.from) : -1;
    const lookBox = lookIdx >= 0 ? boxes[lookIdx] : null;
    const contextBox = lookBox ?? selectedBox;
    const styleLook = bible?.style?.look ?? '';
    const ctx = {
      story: {
        ...(state.story && typeof state.story === 'object' ? state.story : {}),
        style: styleLook,
      },
      shared_prompt: state.prompt ?? '',
      style: styleLook,
      prompt: contextBox?.prompt ?? '',
      clip_beat: contextBox?.beat ?? '',
      cast: entities.map((item) => ({
        id: item.id,
        name: item.name,
        kind: item.kind,
        description: item.description ?? '',
        ...(item.voice ? {voice: item.voice} : {}),
      })),
    };
    if (meta.entity) {
      ctx.entity = {
        id: meta.entity.id,
        name: meta.entity.name,
        kind: meta.entity.kind,
        description: meta.entity.description ?? '',
        voice: meta.entity.voice ?? '',
        pictures: Array.isArray(meta.entity.pictures) ? [...meta.entity.pictures] : [],
        ...(meta.look ? {look: meta.look.description ?? ''} : {}),
      };
    }
    if (meta.look) {
      ctx.look_from_box_id = meta.look.from;
      ctx.look_from_clip = lookIdx >= 0 ? lookIdx + 1 : null;
    }
    return ctx;
  }

  _mountBar(entry, {focus = false} = {}) {
    this._removeBar();
    const session = this.session;
    if (!session || session.fieldId !== entry.meta.id) return;

    entry.composeSubmit = null;
    entry.composeInput = null;
    entry.button.setAttribute('aria-expanded', 'true');
    entry.button.disabled = session.state === 'running';

    const bar = el('div', 'h3fa-bar');
    bar.setAttribute('role', 'region');
    bar.setAttribute('aria-label', `AI assist for ${entry.meta.label}`);
    bar.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      event.stopPropagation();
      if (session.state === 'running') this._cancelRunning(entry);
      else this._clearSession({restoreFocus: true});
    });

    let focusTarget = null;
    if (session.state === 'compose') {
      const nonEmpty = entry.input.value.trim() !== '';
      const steer = el('input', 'h3ct-text h3fa-input');
      steer.type = 'text';
      steer.value = session.feedback;
      steer.placeholder = nonEmpty
        ? 'Optional direction (e.g. tighter, more vivid details)…'
        : 'Optional direction (e.g. noir mood, weathered clothes)…';
      steer.setAttribute('aria-label', `Steering feedback for ${entry.meta.label}`);
      steer.addEventListener('input', () => { session.feedback = steer.value; });
      steer.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') {
          event.preventDefault();
          event.stopPropagation();
          this._submitCompose(entry);
        }
      });
      const submitBtn = button(nonEmpty ? 'Enhance' : 'Generate', `Run AI assist for ${entry.meta.label}`,
        () => this._submitCompose(entry), 'h3ct-primary');
      const cancelBtn = button('Cancel', 'Close AI assist', () => this._clearSession({restoreFocus: true}));
      entry.composeSubmit = submitBtn;
      entry.composeInput = steer;
      const row = el('div', 'h3fa-row');
      row.append(steer, this._styleSelect(entry.meta.label), submitBtn, cancelBtn);
      bar.append(row);
      focusTarget = steer;
    } else if (session.state === 'running') {
      const verb = session.runningKind === 'refine' ? 'Refining'
        : session.runningKind === 'enhance' ? 'Enhancing' : 'Generating';
      const status = el('p', 'h3fa-status', `${verb} ${entry.meta.label}…`);
      status.setAttribute('role', 'status');
      status.setAttribute('aria-live', 'polite');
      const cancelBtn = button('Cancel', 'Cancel AI request', () => this._cancelRunning(entry));
      const row = el('div', 'h3fa-row');
      row.append(status, cancelBtn);
      bar.append(row);
      focusTarget = cancelBtn;
    } else if (session.state === 'preview') {
      if (session.error) {
        const err = el('p', 'h3fa-error', session.error);
        err.setAttribute('role', 'status');
        bar.append(err);
      }
      const area = el('textarea', 'h3ct-text h3fa-proposal');
      area.rows = 3;
      area.value = session.proposal;
      area.setAttribute('aria-label', `Proposed ${entry.meta.label}`);
      const followUp = el('input', 'h3ct-text h3fa-input');
      followUp.type = 'text';
      followUp.value = session.followUp;
      followUp.placeholder = 'Optional refinement (e.g. shorter, emphasize silhouette)…';
      followUp.setAttribute('aria-label', `Follow-up feedback for ${entry.meta.label}`);
      const acceptBtn = button('Accept', `Apply proposal to ${entry.meta.label}`, () => this._accept(entry), 'h3ct-primary');
      acceptBtn.disabled = Boolean(this.page.editor.readOnly?.length);
      const refineBtn = button('Refine', 'Refine this proposal with follow-up feedback', () => this._submitRefine(entry));
      const syncRefine = () => { refineBtn.disabled = !session.followUp.trim() || !session.proposal.trim(); };
      syncRefine();
      area.addEventListener('input', () => { session.proposal = area.value; syncRefine(); });
      followUp.addEventListener('input', () => { session.followUp = followUp.value; syncRefine(); });
      followUp.addEventListener('keydown', (event) => {
        if (event.key === 'Enter' && !refineBtn.disabled) {
          event.preventDefault();
          event.stopPropagation();
          this._submitRefine(entry);
        }
      });
      const tryAgainBtn = button('Try again', 'Generate another option', () => this._submitTryAgain(entry));
      const discardBtn = button('Discard', 'Discard proposal', () => this._clearSession({restoreFocus: true}));
      const followRow = el('div', 'h3fa-row');
      followRow.append(followUp, this._styleSelect(entry.meta.label));
      const actions = el('div', 'h3fa-row');
      actions.append(acceptBtn, refineBtn, tryAgainBtn, discardBtn);
      bar.append(area, followRow, actions);
      focusTarget = area;
    } else if (session.state === 'error') {
      const err = el('p', 'h3fa-error', session.error);
      err.setAttribute('role', 'status');
      const retryBtn = button('Retry', 'Retry AI request', () => this._submitRetry(entry), 'h3ct-primary');
      const cancelBtn = button('Cancel', 'Close AI assist', () => this._clearSession({restoreFocus: true}));
      const actions = el('div', 'h3fa-row');
      actions.append(retryBtn, cancelBtn);
      bar.append(err, actions);
      focusTarget = retryBtn;
    }

    entry.wrap.append(bar);
    this.bar = bar;
    if (focus) focusTarget?.focus?.();
  }

  _submitCompose(entry) {
    const session = this.session;
    if (!session || session.fieldId !== entry.meta.id || session.state !== 'compose' || !this.canAssist()) return;
    session.originalValue = entry.input.value;
    session.initialMode = session.originalValue.trim() ? 'enhance' : 'generate';
    session.initialFeedback = session.feedback.trim();
    session.attempt = 0;
    session.error = '';
    this._runRequest(entry, {
      mode: session.initialMode,
      currentValue: session.originalValue,
      feedback: session.initialFeedback,
      attempt: 0,
      runningKind: session.initialMode,
    });
  }

  _submitRefine(entry) {
    const session = this.session;
    if (!session || session.fieldId !== entry.meta.id || session.state !== 'preview' || !this.canAssist()) return;
    const followUp = session.followUp.trim();
    if (!followUp || !session.proposal.trim()) return;
    session.error = '';
    this._runRequest(entry, {
      mode: 'enhance',
      currentValue: session.proposal,
      feedback: followUp,
      attempt: 0,
      runningKind: 'refine',
    });
  }

  _submitTryAgain(entry) {
    const session = this.session;
    if (!session || session.fieldId !== entry.meta.id || session.state !== 'preview' || !this.canAssist()) return;
    session.error = '';
    session.attempt += 1;
    this._runRequest(entry, {
      mode: session.initialMode,
      currentValue: session.originalValue,
      feedback: session.initialFeedback,
      attempt: session.attempt,
      runningKind: session.initialMode,
    });
  }

  _submitRetry(entry) {
    const session = this.session;
    if (!session || session.fieldId !== entry.meta.id || session.state !== 'error' || !this.canAssist()) return;
    session.error = '';
    this._runRequest(entry, {
      mode: session.initialMode,
      currentValue: session.originalValue,
      feedback: session.initialFeedback,
      attempt: session.attempt,
      runningKind: session.initialMode,
    });
  }

  _cancelRunning(entry) {
    const session = this.session;
    if (!session || session.state !== 'running') return;
    const ctrl = session.controller;
    session.controller = null;
    session.requestSeq = ++this.requestSeq;
    session.runningKind = null;
    session.state = session.hasProposal ? 'preview' : 'compose';
    ctrl?.abort();
    const live = this.fields.get(session.fieldId) ?? entry;
    if (live) this._mountBar(live, {focus: true});
  }

  async _runRequest(entry, {mode, currentValue, feedback, attempt, runningKind}) {
    const session = this.session;
    if (!session) return;
    const seq = ++this.requestSeq;
    const controller = new AbortController();
    session.requestSeq = seq;
    session.controller = controller;
    session.state = 'running';
    session.runningKind = runningKind;
    session.error = '';
    this._mountBar(entry, {focus: false});

    const payload = {
      field_key: entry.meta.fieldKey,
      mode,
      style: this.selectedStyle,
      current_value: mode === 'enhance' ? currentValue : '',
      feedback,
      attempt,
      item_label: entry.meta.itemLabel ?? '',
      context: this._buildContext(entry.meta),
    };

    try {
      const res = await this.page.editor.host.assistPromptField(payload, {signal: controller.signal});
      if (this.session !== session || session.requestSeq !== seq || controller.signal.aborted) return;
      const text = typeof res?.text === 'string' ? res.text : '';
      if (!text.trim()) throw new Error('The AI returned an empty suggestion. Try again.');
      session.controller = null;
      session.runningKind = null;
      session.proposal = text;
      session.hasProposal = true;
      session.followUp = '';
      session.error = '';
      session.state = 'preview';
      const live = this.fields.get(session.fieldId) ?? entry;
      if (live) this._mountBar(live, {focus: true});
    } catch (err) {
      if (this.session !== session || session.requestSeq !== seq) return;
      session.controller = null;
      session.runningKind = null;
      if (controller.signal.aborted || err?.name === 'AbortError') {
        session.state = session.hasProposal ? 'preview' : 'compose';
      } else {
        session.error = formatUserError(err, 'Could not generate suggestion.');
        session.state = session.hasProposal ? 'preview' : 'error';
      }
      const live = this.fields.get(session.fieldId) ?? entry;
      if (live) this._mountBar(live, {focus: true});
    }
  }

  _accept(entry) {
    const session = this.session;
    if (!session || session.fieldId !== entry.meta.id || session.state !== 'preview') return;
    const accepted = session.proposal;
    const live = this.fields.get(session.fieldId) ?? entry;
    this._clearSession({restoreFocus: false});
    if (!live) return;
    live.input.value = accepted;
    live.input.dispatchEvent(new Event('input', {bubbles: true}));
    live.input.focus?.();
  }
}

export class CastPage {
  constructor(editor) {
    ensureStyle();
    this.editor = editor;
    this.view = null;
    this.selectedId = null;
    this.note = '';
    this.drafts = new Map();
    this.replacing = null;
    this.addingPicture = false;
    this.choosingLook = null;
    this.lengths = new Map();
    this.playing = null;
    this.busy = false;
    this.aiBusy = false;
    this.aiStatus = '';
    this.aiError = false;
    this.refreshing = false;
    this.timer = null;
    this.asked = 0;
    this.activePopover = null;
    this.importPickerOpen = false;
    this.importAssets = [];
    this.importLoading = false;
    this.importError = '';
    this.importQuery = '';
    this.importKind = '';
    this.importSelected = new Set();
    this.importFailedThumbs = new Set();
    this.importSearchTimer = null;
    this.importLoadSeq = 0;
    this.castAssist = new CastFieldAssist(this);
    this.root = el('div', 'h3cc-cast');
    this.aiBar = this._createAiBar();
    this.noteEl = el('p', 'h3cc-note');
    this.noteEl.setAttribute('aria-live', 'polite');
    this.fieldset = el('fieldset', 'h3cc-fieldset');
    this.root.append(this.aiBar, this.noteEl, this.fieldset);
    this.preparation = editor.host.referenceCatalog ? new ReferencePreparationPanel(editor) : null;
  }

  _createAiBar() {
    const section = el('section', 'h3cc-ai-bar');
    section.setAttribute('aria-label', 'AI Cast Director');
    const head = el('div', 'h3cc-ai-head');
    const headText = el('div', 'h3cc-ai-head-text');
    headText.append(
      el('span', 'h3cc-ai-title', 'AI Cast Director'),
      el('span', 'h3cc-ai-sub', 'Create, update, and bind characters, places, and props with AI'),
    );
    this.prepareReferencesBtn = button(
      'Prepare references',
      'Open the References workspace to generate or approve reference images',
      () => this.root.dispatchEvent(new CustomEvent('h3c-show-page', {bubbles: true, detail: {page: 'prepare'}})),
      'h3cc-prepare-refs-link',
    );
    head.append(headText, this.prepareReferencesBtn);
    const controls = el('div', 'h3cc-ai-controls');
    this.aiInput = el('input', 'h3ct-text h3cc-ai-input');
    this.aiInput.type = 'text';
    this.aiInput.setAttribute('aria-label', 'Cast AI instruction');
    this.aiInput.placeholder = 'Describe characters/places to create or update, or leave blank to extract from story & clips';
    this.aiInput.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        event.stopPropagation();
        this.runCastAi();
      }
    });
    this.aiModeSelect = el('select', 'h3ct-select h3cc-ai-mode');
    this.aiModeSelect.setAttribute('aria-label', 'Cast AI mode');
    for (const [value, label] of CAST_AI_MODES) this.aiModeSelect.append(option(value, label));
    this.aiRunBtn = button('Generate / Update Cast', 'Run AI Cast Director to create, update, and bind Cast entities',
      () => this.runCastAi(), 'h3ct-primary h3cc-ai-run');
    this.aiCancelBtn = button('Cancel', 'Cancel the running AI Cast job', () => this.cancelCastAi(), 'h3cc-ai-cancel');
    this.aiCancelBtn.hidden = true;
    controls.append(this.aiInput, this.aiModeSelect, this.aiRunBtn, this.aiCancelBtn);
    this.aiStatusEl = el('p', 'h3cc-ai-status');
    this.aiStatusEl.setAttribute('role', 'status');
    this.aiStatusEl.setAttribute('aria-live', 'polite');
    this.aiStatusEl.hidden = true;
    section.append(head, controls, this.aiStatusEl);
    return section;
  }

  _syncAiBar() {
    if (!this.aiBar) return;
    const locked = Boolean(this.editor.readOnly?.length);
    const disabled = locked || this.busy || this.aiBusy;
    if (this.aiInput) this.aiInput.disabled = disabled;
    if (this.aiModeSelect) this.aiModeSelect.disabled = disabled;
    if (this.aiRunBtn) this.aiRunBtn.disabled = disabled;
    if (this.aiCancelBtn) this.aiCancelBtn.hidden = !this.aiBusy;
    if (this.aiStatusEl) {
      setText(this.aiStatusEl, this.aiStatus || '');
      this.aiStatusEl.hidden = !this.aiStatus;
      this.aiStatusEl.classList.toggle('problem', Boolean(this.aiError));
    }
  }

  async runCastAi() {
    if (this.aiBusy || this.busy || this.editor.readOnly?.length) return null;
    const instruction = String(this.aiInput?.value ?? '').trim();
    const mode = this.aiModeSelect?.value || 'sync';
    if (typeof this.editor.host?.runStoryCast !== 'function') {
      this.aiError = true;
      this.aiStatus = 'AI Cast generation is unavailable on this host.';
      this._syncAiBar();
      return null;
    }
    this.aiBusy = true;
    this.aiError = false;
    this.aiStatus = 'Updating Cast with AI…';
    this._syncAiBar();
    this.render();
    try {
      const res = await this.editor.host.runStoryCast({
        instruction,
        mode,
        bindClips: true,
        onProgress: (view) => {
          const msg = view?.progress || view?.message;
          if (msg) {
            this.aiStatus = String(msg);
            this._syncAiBar();
          }
        },
      });
      if (instruction && this.aiInput) this.aiInput.value = '';
      const summaryParts = [];
      const changes = formatCastChanges(res?.cast_changes);
      if (changes) summaryParts.push(changes);
      const bound = Array.isArray(res?.bound_box_ids) ? res.bound_box_ids.length : 0;
      if (bound > 0) summaryParts.push(`bound ${bound} ${bound === 1 ? 'clip' : 'clips'}`);
      const notes = Array.isArray(res?.notes) ? res.notes.filter(Boolean) : [];
      this.aiStatus = summaryParts.length
        ? `${summaryParts.join('; ')}.`
        : (notes[0] || 'Cast is up to date.');
      this.aiError = false;
      this.viewSignature = null;
      if (this.editor.state.bible) await this.refresh({force: true});
      else this.render();
      return res;
    } catch (error) {
      this.aiError = true;
      this.aiStatus = formatUserError(error, 'Could not update Cast with AI. Try again.');
      return null;
    } finally {
      this.aiBusy = false;
      this._syncAiBar();
      this.render();
    }
  }

  cancelCastAi() {
    this.editor.host?.cancelStoryJob?.();
  }

  destroy() {
    this.closePopover();
    this.castAssist?.dispose();
    this.preparation?.destroy();
    this.refreshAbort?.abort();
    this.refreshAbort = null;
    this.inFlight = null;
    clearTimeout(this.timer);
    this.timer = null;
    this.stopPlaying();
  }

  bibleSignature(state = this.editor.state) {
    return JSON.stringify([
      state.bible ?? null,
      state.prompt ?? '',
      (state.boxes ?? []).map((box) => [box.id, box.prompt ?? '', box.cast ?? null, box.schedule ?? null,
        box.source ?? null, !!box.cut, !!box.new_scene, box.join ?? null]),
    ], (_k, v) => (typeof v === 'bigint' ? `${v}n` : v));
  }

  // The Cast registry status of the current Timeline, unless it changes before the answer comes.
  async refresh({force = false} = {}) {
    clearTimeout(this.timer);
    this.timer = null;
    if (!this.editor.state.bible) {
      this.refreshAbort?.abort();
      this.refreshAbort = null;
      this.inFlight = null;
      this.view = null;
      this.viewSignature = null;
      this.render();
      return;
    }
    const sig = this.bibleSignature(this.editor.state);
    if (!force && this.view && this.viewSignature === sig) {
      return;
    }
    if (!force && this.inFlight && this.inFlight.sig === sig) {
      return this.inFlight.promise;
    }
    this.refreshAbort?.abort();
    const controller = this.refreshAbort = new AbortController();
    const asked = ++this.asked;
    this.refreshing = true;
    const run = (async () => {
      let answer;
      try {
        answer = await this.editor.host.bible({action: 'status', timeline: this.editor.state}, {signal: controller.signal});
      } catch (error) {
        if (controller.signal.aborted || error?.name === 'AbortError') return;
        answer = {ok: false, error: error.message};
      }
      if (asked !== this.asked || controller.signal.aborted) return;
      this.refreshing = false;
      if (!answer?.ok) this.note = answer?.error ?? 'Cast status could not be read.';
      else if (this.bibleSignature(this.editor.state) === sig) {
        this.view = answer;
        this.viewSignature = sig;
      }
      this.render();
    })();
    const entry = {sig, promise: run};
    this.inFlight = entry;
    try { await run; } finally {
      if (this.inFlight === entry) this.inFlight = null;
      if (this.refreshAbort === controller) this.refreshAbort = null;
      if (asked === this.asked) this.refreshing = false;
    }
  }

  changed() {
    this.preparation?.refresh();
    this.render();
    clearTimeout(this.timer);
    this.timer = null;
    if (!this.editor.state.bible) {
      this.refreshAbort?.abort();
      this.refreshAbort = null;
      this.inFlight = null;
      this.view = null;
      this.viewSignature = null;
      return;
    }
    if (this.view && this.viewSignature === this.bibleSignature(this.editor.state)) return;
    this.timer = setTimeout(() => this.refresh(), 300);
  }

  open(entityId) {
    this.selectedId = entityId;
    this.render();
    this.root.dispatchEvent(new CustomEvent('h3c-show-page', {bubbles: true, detail: {page: 'cast'}}));
  }

  // Changes

  // Sends `body` with the current Timeline; the answer lands as one edit unless a box it changes, or the bible,
  // changed while it was computed. Returns whether it landed.
  async change(body, {clear = [], without = null, note = null} = {}) {
    if (this.busy || this.editor.readOnly?.length) return false;
    this.refreshAbort?.abort();
    this.refreshAbort = null;
    this.inFlight = null;
    const state = this.editor.state;
    const sentPrompts = new Map(state.boxes.map((box) => [box.id, box.prompt]));
    const sentPromptSpecs = new Map(state.boxes.map((box) => [box.id, JSON.stringify(box.prompt_spec ?? null)]));
    const sentBible = JSON.stringify(state.bible ?? null);
    const timeline = JSON.parse(model.serialize(state));
    const sentText = model.serialize(state), revision = this.editor.editRevision ?? 0;
    this.busy = true;
    this.render();
    let answer;
    try {
      answer = await this.editor.host.bible({...body, timeline});
    } catch (error) {
      answer = {ok: false, error: error.message};
    }
    this.busy = false;
    const now = this.editor.state;
    const find = (id) => now.boxes.find((box) => box.id === id);
    const touched = [...new Set([
      ...Object.keys(answer?.prompts ?? {}),
      ...Object.keys(answer?.prompt_specs ?? {}),
      ...Object.keys(answer?.casts ?? {}),
    ])];
    if (!answer?.ok) this.note = answer?.error ?? 'Cast could not be updated.';
    else if ((body.action === 'assign' && (this.editor.editRevision !== undefined && this.editor.editRevision !== revision
        || this.editor.promptForm?.hasDrafts() || model.serialize(now) !== sentText))
        || JSON.stringify(now.bible ?? null) !== sentBible
        || touched.some((id) => find(id)?.prompt !== sentPrompts.get(id)
          || JSON.stringify(find(id)?.prompt_spec ?? null) !== sentPromptSpecs.get(id))) {
      this.note = STALE;
    } else {
      if (body.action === 'assign') {
        if (answer.changed === false) { this.editor.promptForm?.focusSubject(answer.subject); return true; }
        const index = now.boxes.findIndex((b) => b.id === body.box), entity = now.bible.entities.find((e) => e.id === body.entity);
        const ti = tracks.enabled(now) ? tracks.buildIndex(now) : null;
        const pictures = picturesAt(entity, now.boxes, index, ti);
        const refs = this.editor.referenceOptions?.();
        const problem = refs && pictures.find((name) => !model.referenceEnabled(now, name)
          || !refs.some((ref) => ref.name === name && !ref.problem && !ref.conflict));
        if (problem) { this.note = `${problem} is missing, disabled or conflicting. Fix it before adding Cast.`; this.render(); return false; }
        if (this.editor.connectedSets) {
          const trial = structuredClone(now);
          if (answer.prompt_specs?.[body.box]) trial.boxes[index].prompt_spec = structuredClone(answer.prompt_specs[body.box]);
          trial.boxes[index].prompt = answer.prompts[body.box];
          const connected = this.editor.connectedSets();
          const context = this.editor.host.context();
          const renderIndex = model.buildAudioIndex(now, ti);
          const before = model.describeBox(now, index, connected, context, renderIndex).problems;
          const problems = model.describeBox(trial, index, connected, context, renderIndex).problems
            .filter((p) => !before.includes(p));
          if (problems.length) { this.note = problems.join(' '); this.render(); return false; }
        }
      }
      for (const key of clear) this.drafts.delete(key);
      this.note = note && !Object.keys(answer.prompts ?? {}).length ? note : noteFor(answer);
      if ('bible' in answer) now.bible = answer.bible;
      for (const [id, cast] of Object.entries(answer.casts ?? {})) find(id).cast = cast;
      for (const [id, spec] of Object.entries(answer.prompt_specs ?? {})) {
        const box = find(id);
        if (box) box.prompt_spec = structuredClone(spec);
      }
      for (const [id, prompt] of Object.entries(answer.prompts ?? {})) find(id).prompt = prompt;
      for (const [id, schedule] of Object.entries(answer.schedules ?? {})) find(id).schedule = schedule;
      if (without) {
        for (const box of now.boxes) if (box.schedule) box.schedule = scheduleWithout(box.schedule, ...without);
      }
      this.viewSignature = null;
      this.editor.commit();
      // A voice clip's card follows its character; the editor's commit() leaves the reference cards as they were.
      this.editor.renderRefmods();
      this.editor.host.undoStep?.();
      if (body.action === 'assign') this.editor.promptForm?.focusSubject(answer.subject);
      return true;
    }
    this.render();
    return false;
  }

  async addEntity(kind = 'character') {
    const current = this.editor.state.bible ? structuredClone(this.editor.state.bible) : {entities: [], next: 1};
    const number = nextEntityNumber(current);
    const made = {id: `e${number}`, kind, name: nextEntityName(current, kind), pictures: [], description: '', looks: []};
    current.entities.push(made);
    current.next = number + 1;
    if (await this.change({action: 'apply', bible: current}, {note: `Added ${made.name} to Cast.`})) {
      this.selectedId = made.id;
      this.replacing = null;
      this.addingPicture = false;
      this.choosingLook = null;
      this.render();
      return true;
    }
    return false;
  }

  applyEntity(next, options) {
    const bible = this.editor.state.bible;
    const entities = Array.isArray(bible?.entities) ? bible.entities : [];
    return this.change({action: 'apply', bible: {...structuredClone(bible),
      entities: entities.map((item) => item.id === next.id ? next : structuredClone(item))}}, options);
  }

  // What clip `index` can pin: its scheduled characters, then scheduled props, then its place.
  pinTargets(index) {
    const {bible, boxes} = this.editor.state;
    if (!bible || !boxes[index]) return [];
    const schedule = scheduleFor(boxes[index], bible);
    const known = new Map((Array.isArray(bible.entities) ? bible.entities : []).map((entity) => [entity.id, entity]));
    const scheduled = (Array.isArray(schedule.entities) ? schedule.entities : []).map((id) => known.get(id));
    const characters = scheduled.filter((entity) => entity?.kind === 'character');
    const props = scheduled.filter((entity) => entity?.kind === 'prop');
    const place = known.get(schedule.place);
    return [...characters, ...props, ...(place ? [place] : [])].map(({id, name}) => ({id, name}));
  }

  // Pins `seconds` into box `boxId`'s take for entity `entityId`, as one Cast edit. Returns whether it landed.
  async pin(entityId, boxId, seconds) {
    const {bible, boxes} = this.editor.state;
    const at = boxes.findIndex((box) => box.id === boxId);
    const entity = bible?.entities?.find((item) => item.id === entityId);
    if (at < 0 || !entity) return false;
    const frame = Math.min(Math.max(Math.round(seconds * model.FPS), 0), boxes[at].frames - 1);
    return this.applyEntity(withPin(entity, boxId, frame),
      {note: `Pinned clip ${at + 1} at ${model.seconds(frame)} s for ${entity.name}.`});
  }

  // The kept entity keeps its own voice clip, or takes the merged one's when it is a character without one; any other
  // clip leaves the Timeline.
  async merge(entity, into) {
    const bible = this.editor.state.bible;
    const rest = {...structuredClone(bible), entities: structuredClone(bible.entities.filter((item) => item.id !== entity.id))};
    const kept = rest.entities.find((item) => item.id === into);
    const passed = entity.voice_clip && kept?.kind === 'character' && !kept.voice_clip;
    if (passed) kept.voice_clip = entity.voice_clip;
    const edit = () => this.change({action: 'apply', bible: rest, links: mergeLinks(this.view, entity.id, into)},
      {without: [entity.id, into]});
    if (await (entity.voice_clip && !passed ? this.voiceEdit((state) => dropVoiceClip(state, entity.voice_clip), edit)
      : edit())) {
      this.selectedId = into;
      this.render();
    }
  }

  remove(entity) {
    const bible = this.editor.state.bible;
    const links = {};
    for (const item of this.view?.subjects ?? []) {
      if (item.entity === entity.id) (links[item.box] ??= {})[item.label] = null;
    }
    const edit = () => this.change({action: 'apply', bible: {...structuredClone(bible),
      entities: structuredClone(bible.entities.filter((item) => item.id !== entity.id))}, links}, {without: [entity.id]});
    return entity.voice_clip ? this.voiceEdit((state) => dropVoiceClip(state, entity.voice_clip), edit) : edit();
  }

  // A character that becomes a place or a prop leaves its voice clip.
  setKind(entity, kind) {
    const next = {...structuredClone(entity), kind};
    if (kind === 'character' || !entity.voice_clip) return this.applyEntity(next);
    delete next.voice_clip;
    return this.voiceEdit((state) => dropVoiceClip(state, entity.voice_clip), () => this.applyEntity(next));
  }

  // A Cast edit that also changes the Timeline's voice clips: `prepare(state)` changes them before `edit()` sends the
  // Timeline, so they land in its one Timeline edit; when it doesn't land, they and the reference switches go back.
  async voiceEdit(prepare, edit) {
    this.stopPlaying();
    const state = this.editor.state;
    const saved = {voice_clips: structuredClone(state.voice_clips), disabled_refs: structuredClone(state.disabled_refs)};
    prepare(state);
    let landed = false;
    try {
      landed = await edit();
    } finally {
      if (!landed) {
        for (const [key, value] of Object.entries(saved)) {
          if (value === undefined) delete state[key];
          else state[key] = value;
        }
        this.render();
      }
    }
    return landed;
  }

  // Upload… or a file dropped on a character's Voice clip row. The file is uploaded and read first, and a failure
  // shows its reason with nothing changed; then the character's slot, or the first free one, takes the file.
  async uploadClip(entity, file) {
    if (this.busy) return false;
    this.busy = true;
    this.note = 'Uploading the voice clip…';
    this.render();
    let upload = null;
    try {
      upload = await this.editor.host.uploadAudio(file);
    } catch (error) {
      this.note = error.message;
    }
    this.busy = false;
    const now = upload && this.entityNow(entity.id);
    if (!now) {
      if (upload) this.note = `${entity.name} was deleted while the clip was uploading.`;
      this.render();
      return false;
    }
    this.lengths.set(fileKey(upload.file), upload.duration);
    const slot = now.voice_clip ?? freeVoiceSlot(this.editor.state);
    return this.voiceEdit((state) => setVoiceClip(state, slot, upload.file),
      () => this.applyEntity({...structuredClone(now), voice_clip: slot}));
  }

  removeClip(entity) {
    const {voice_clip: slot, ...rest} = structuredClone(entity);
    return this.voiceEdit((state) => dropVoiceClip(state, slot), () => this.applyEntity(rest));
  }

  // Saves box `boxId`'s schedule as one Timeline edit.
  saveSchedule(boxId, schedule) {
    const box = this.editor.state.boxes.find((item) => item.id === boxId);
    if (!box || this.busy) return;
    box.schedule = schedule;
    this.editor.commit();
  }

  async addToClip(boxId, entityId) {
    if (this.editor.promptDraftsReady?.() === false) return false;
    if (this.editor.pickedLayer?.()) this.editor.pick(boxId);
    return this.change({action: 'assign', box: boxId, entity: entityId});
  }

  // Rendering

  pictures() {
    return (this.editor.referenceOptions?.() ?? []).filter((ref) => ref.name.startsWith('image'));
  }

  entityPreview(entity, boxId = null) {
    if (!entity) return { src: null, slot: null, title: '' };
    const boxes = this.editor.state?.boxes ?? [];
    const boxIndex = boxId ? boxes.findIndex((b) => b.id === boxId) : -1;
    const baseSlots = Array.isArray(entity.pictures) ? entity.pictures : [];
    const ti = tracks.enabled(this.editor.state) ? tracks.buildIndex(this.editor.state) : null;
    const atSlots = boxIndex >= 0 && Array.isArray(entity.pictures) ? picturesAt(entity, boxes, boxIndex, ti) : [];
    const slots = [...new Set([...atSlots, ...baseSlots])];
    const refs = this.pictures();
    for (const slot of slots) {
      const ref = refs.find((item) => item.name === slot);
      if (!ref) continue;
      const src = ref.preview ?? (ref.mediaFile ? this.editor.host?.viewUrl?.(ref.mediaFile) : null);
      if (src) return { src, slot: ref.name, title: ref.title || '' };
    }
    return { src: null, slot: slots[0] ?? null, title: '' };
  }

  entityFallback(entity) {
    const wrap = el('span', 'h3cc-tile-fallback');
    wrap.setAttribute('aria-hidden', 'true');
    wrap.append(icon(kindIcon(entity?.kind)), el('span', 'h3cc-tile-monogram', monogramFor(entity?.name)));
    return wrap;
  }

  livePopoverTrigger(current = this.activePopover) {
    if (!current) return null;
    if (current.trigger?.isConnected !== false) return current.trigger;
    const key = current.triggerKey;
    const container = this.editor?.castChipsEl;
    if (!key || !container) return current.trigger ?? null;
    const findKey = (node) => {
      for (const child of node.children ?? []) {
        if (child.dataset?.key === key) return child;
        const found = findKey(child);
        if (found) return found;
      }
      return null;
    };
    return findKey(container) ?? current.trigger ?? null;
  }

  closePopover({ restoreFocus = true } = {}) {
    const current = this.activePopover;
    if (!current) return;
    const liveTrigger = this.livePopoverTrigger(current);
    this.activePopover = null;
    current.cleanup?.();
    current.el?.remove?.();
    current.trigger?.setAttribute?.('aria-expanded', 'false');
    liveTrigger?.setAttribute?.('aria-expanded', 'false');
    if (current.focusTrap) {
      current.focusTrap.deactivate({ restoreFocus });
    } else if (restoreFocus && liveTrigger && liveTrigger.isConnected !== false) {
      liveTrigger.focus?.({ preventScroll: true });
    }
  }

  positionPopover(popover, trigger) {
    const rect = trigger?.getBoundingClientRect?.();
    if (!rect || (!rect.width && !rect.height)) return;
    const vw = typeof globalThis.window !== 'undefined' && Number.isFinite(globalThis.window.innerWidth)
      ? globalThis.window.innerWidth : 1280;
    const vh = typeof globalThis.window !== 'undefined' && Number.isFinite(globalThis.window.innerHeight)
      ? globalThis.window.innerHeight : 800;
    const popRect = popover?.getBoundingClientRect?.();
    const width = Math.min(256, popRect?.width || popover?.offsetWidth || 256);
    const popH = Math.min(340, popRect?.height || popover?.offsetHeight || 220);
    const left = Math.max(8, Math.min(rect.left, vw - width - 8));
    const spaceBelow = vh - rect.bottom - 12;
    const top = spaceBelow < popH && rect.top > spaceBelow
      ? Math.max(8, rect.top - popH - 6)
      : Math.max(8, Math.min(rect.bottom + 6, vh - popH - 8));
    popover.style.left = `${Math.round(left)}px`;
    popover.style.top = `${Math.round(top)}px`;
  }

  toggleEntityPopover({ mode, box, trigger, requireCastLink = false }) {
    ensureStyle();
    const triggerKey = trigger?.dataset?.key ?? null;
    const sameOpen = this.activePopover && (
      this.activePopover.trigger === trigger
      || (this.activePopover.mode === mode && triggerKey && this.activePopover.triggerKey === triggerKey && this.activePopover.boxId === box.id)
    );
    if (sameOpen) {
      this.closePopover({ restoreFocus: true });
      return;
    }
    this.closePopover({ restoreFocus: false });
    const isPlace = mode === 'place';
    const popover = el('div', 'h3cc-popover');
    popover.tabIndex = -1;
    popover.setAttribute('role', 'dialog');
    popover.setAttribute('aria-modal', 'true');
    popover.setAttribute('aria-label', isPlace ? 'Choose clip place' : 'Add from Cast');
    popover.dataset.mode = mode;

    const head = el('div', 'h3cc-popover-head');
    head.append(el('span', 'h3cc-popover-title', isPlace ? 'Clip place' : 'Add from Cast'));
    let clearBtn = null;
    if (isPlace) {
      clearBtn = el('button', 'h3cc-popover-clear', 'None / Clear');
      clearBtn.type = 'button';
      clearBtn.dataset.action = 'clear-place';
      clearBtn.addEventListener('click', (event) => {
        event.preventDefault?.();
        event.stopPropagation?.();
        const liveBox = this.editor.state?.boxes?.find((b) => b.id === box.id) ?? box;
        this.closePopover({ restoreFocus: true });
        const base = liveBox?.schedule ?? scheduleFor(liveBox, this.editor.state.bible);
        this.saveSchedule(liveBox.id, { ...base, place: null });
      });
      head.append(clearBtn);
    }
    popover.append(head);

    const getItems = () => {
      const all = Array.isArray(this.editor.state?.bible?.entities) ? this.editor.state.bible.entities : [];
      return isPlace ? all.filter((e) => e.kind === 'place') : all.filter((e) => e.kind !== 'place');
    };

    const initialItems = getItems();
    let searchInput = null;
    if (initialItems.length > 6) {
      searchInput = el('input', 'h3cc-popover-search');
      searchInput.type = 'search';
      searchInput.placeholder = isPlace ? 'Filter places…' : 'Filter Cast…';
      searchInput.setAttribute('aria-label', isPlace ? 'Filter places' : 'Filter Cast');
      popover.append(searchInput);
    }

    const body = el('div', 'h3cc-popover-body');
    popover.append(body);

    const syncLiveAnchor = () => {
      if (this.activePopover?.el !== popover) return;
      const liveTrigger = this.livePopoverTrigger(this.activePopover);
      if (liveTrigger) {
        this.activePopover.trigger = liveTrigger;
        liveTrigger.setAttribute?.('aria-expanded', 'true');
        this.positionPopover(popover, liveTrigger);
      }
    };

    const renderBody = () => {
      const liveBox = this.editor.state?.boxes?.find((b) => b.id === box.id) ?? box;
      const items = getItems();
      const query = (searchInput?.value ?? '').trim().toLowerCase();
      if (clearBtn) clearBtn.setAttribute('aria-pressed', String(!liveBox?.schedule?.place));
      if (!items.length) {
        const empty = el('div', 'h3cc-popover-empty');
        empty.append(el('span', null, isPlace ? 'No places in Cast yet.' : 'No Cast entities yet.'));
        const openCast = button('Open Cast', 'Open the Cast page to create entities', () => {
          this.closePopover();
          this.open(null);
        });
        empty.append(openCast);
        body.replaceChildren(empty);
        syncLiveAnchor();
        return;
      }
      const shown = query
        ? items.filter((e) => `${e.name} ${e.kind}`.toLowerCase().includes(query))
        : items;
      if (!shown.length) {
        const empty = el('div', 'h3cc-popover-empty');
        empty.append(el('span', null, 'No matching Cast entries.'));
        body.replaceChildren(empty);
        syncLiveAnchor();
        return;
      }
      const schedule = scheduleFor(liveBox, this.editor.state.bible);
      const castIds = new Set(Object.values(liveBox?.cast ?? {}));
      const attachedSet = isPlace
        ? new Set(liveBox?.schedule?.place ? [liveBox.schedule.place] : [])
        : new Set((schedule.entities ?? []).filter((id) => !requireCastLink || castIds.has(id)));
      const grid = el('div', 'h3cc-popover-grid');
      for (const entity of shown) {
        const attached = attachedSet.has(entity.id);
        const preview = this.entityPreview(entity, liveBox.id);
        const item = el('button', `h3cc-popover-item${attached ? ' is-attached' : ''}`);
        item.type = 'button';
        item.dataset.entity = entity.id;
        item.setAttribute('aria-pressed', String(attached));
        item.title = `${entity.name} · ${kindLabel(entity.kind)}${attached ? ' · In clip' : ''}`;

        const thumb = el('span', 'h3cc-popover-thumb');
        if (preview.src) {
          const img = el('img');
          img.src = preview.src;
          img.alt = '';
          img.loading = 'lazy';
          img.draggable = false;
          img.addEventListener('error', () => img.replaceWith(this.entityFallback(entity)));
          thumb.append(img);
        } else {
          thumb.append(this.entityFallback(entity));
        }
        if (attached) {
          const check = el('span', 'h3cc-popover-check');
          check.setAttribute('aria-hidden', 'true');
          check.append(icon('check'));
          thumb.append(check);
        }
        item.append(thumb, el('span', 'h3cc-popover-name', entity.name));

        item.addEventListener('click', (event) => {
          event.preventDefault?.();
          event.stopPropagation?.();
          const currentBox = this.editor.state?.boxes?.find((b) => b.id === box.id) ?? box;
          if (isPlace) {
            this.closePopover({ restoreFocus: true });
            const base = currentBox.schedule ?? scheduleFor(currentBox, this.editor.state.bible);
            if (currentBox.schedule?.place === entity.id) {
              this.saveSchedule(currentBox.id, { ...base, place: null });
            } else {
              this.addToClip(currentBox.id, entity.id);
            }
            return;
          }
          if (!requireCastLink && currentBox.schedule?.entities?.includes(entity.id)) {
            this.saveSchedule(currentBox.id, scheduleWithout(currentBox.schedule, entity.id));
            if (this.activePopover?.el === popover) renderBody();
          } else {
            if (requireCastLink) this.closePopover({ restoreFocus: true });
            Promise.resolve(this.addToClip(currentBox.id, entity.id)).then(() => {
              if (this.activePopover?.el === popover) renderBody();
            });
          }
        });
        grid.append(item);
      }
      body.replaceChildren(grid);
      syncLiveAnchor();
    };

    searchInput?.addEventListener('input', renderBody);
    renderBody();

    const onKeyDown = (event) => {
      if (event.key !== 'Escape') return;
      event.preventDefault?.();
      event.stopPropagation?.();
      this.closePopover({ restoreFocus: true });
    };
    const onOutside = (event) => {
      const target = event?.target;
      const liveTrigger = this.livePopoverTrigger();
      if (target && (popover.contains?.(target) || trigger.contains?.(target) || liveTrigger?.contains?.(target))) return;
      this.closePopover();
    };
    const onScroll = (event) => {
      const target = event?.target;
      if (target && popover.contains?.(target)) return;
      this.closePopover();
    };
    const onResize = () => this.closePopover();
    popover.addEventListener('keydown', onKeyDown);
    document.addEventListener?.('pointerdown', onOutside, true);
    document.addEventListener?.('keydown', onKeyDown, true);
    document.addEventListener?.('scroll', onScroll, true);
    globalThis.window?.addEventListener?.('resize', onResize);
    const cleanup = () => {
      document.removeEventListener?.('pointerdown', onOutside, true);
      document.removeEventListener?.('keydown', onKeyDown, true);
      document.removeEventListener?.('scroll', onScroll, true);
      globalThis.window?.removeEventListener?.('resize', onResize);
    };

    (document.body ?? this.root).append(popover);
    trigger?.setAttribute?.('aria-expanded', 'true');
    const firstButton = (node) => {
      for (const child of node.children ?? []) {
        if (child.tagName === 'BUTTON' && !child.disabled) return child;
        const found = firstButton(child);
        if (found) return found;
      }
      return null;
    };
    const popoverState = { el: popover, trigger, triggerKey, mode, boxId: box.id, cleanup, focusTrap: null };
    const focusTrap = createModalFocusManager({
      container: popover,
      initialFocus: () => searchInput ?? firstButton(popover) ?? popover,
      fallbackFocus: () => this.livePopoverTrigger(popoverState),
    });
    popoverState.focusTrap = focusTrap;
    this.activePopover = popoverState;
    this.positionPopover(popover, trigger);
    focusTrap.activate();
    return popover;
  }

  // The wording in force at box `index`, as the last status gave it.
  wordingAt(entity, index) {
    const look = this.view?.in_force?.[entity.id]?.[index] ?? 0;
    return look ? (entity.looks ?? [])[look - 1]?.description ?? entity.description : entity.description;
  }

  // Box `boxId`'s subjects as squared visual tiles for the Box page: scheduled entities with hover-corner ×,
  // inline + add tile, compact visual Place chip, and unlinked subject chips.
  chips(boxId) {
    ensureStyle();
    const bible = this.editor.state.bible;
    const box = this.editor.state.boxes.find((item) => item.id === boxId);
    if (!bible || !box) return [];
    const entities = Array.isArray(bible.entities) ? bible.entities : [];
    const byId = new Map(entities.map((entity) => [entity.id, entity]));
    const found = chipsFor(bible, this.view, this.editor.state.boxes, boxId);
    const unlinked = (chip) => this.unlinkedChip(chip, bible, boxId);
    if (!box.schedule) {
      return [...found.map((chip) => (chip.entity ? this.linkedChip(box, chip, byId) : unlinked(chip))),
        this.scheduleAdd(box, { tile: true })];
    }
    const linked = new Map(found.filter((chip) => chip.entity).map((chip) => [chip.entity, chip]));
    const scheduled = Array.isArray(box.schedule.entities) ? box.schedule.entities : [];
    return [...scheduled.filter((id) => byId.has(id))
      .map((id) => this.scheduledChip(box, id, linked.get(id), byId)),
    this.scheduleAdd(box, { tile: true }), this.schedulePlace(box), ...found.filter((chip) => !chip.entity).map(unlinked)];
  }

  entityTileButton(box, entity, { isPlace = false, caption = null } = {}) {
    const name = entity.name;
    const preview = this.entityPreview(entity, box.id);
    const open = el('button', 'h3cc-tile-open h3cc-chip-open');
    open.type = 'button';
    const hint = preview.src ? 'Click to preview' : 'Click to open in Cast';
    open.title = `${name} · ${kindLabel(entity.kind)}${isPlace ? ' · Clip place' : ''} · ${hint}`;
    open.setAttribute('aria-label', preview.src ? `Preview ${name}` : `Open ${name} on the Cast page`);
    if (preview.src) {
      open.setAttribute('aria-haspopup', 'dialog');
      const img = el('img', 'h3cc-tile-img');
      img.src = preview.src;
      img.alt = '';
      img.loading = 'lazy';
      img.draggable = false;
      img.addEventListener('error', () => img.replaceWith(this.entityFallback(entity)));
      open.append(img);
    } else {
      open.append(this.entityFallback(entity));
    }
    const scrim = el('span', 'h3cc-tile-scrim');
    scrim.append(el('span', 'h3cc-chip-text', caption ?? name));
    open.append(scrim);
    if (isPlace) {
      const badge = el('span', 'h3cc-tile-place-badge');
      badge.setAttribute('aria-hidden', 'true');
      badge.append(icon('marker'));
      open.append(badge);
    }
    open.addEventListener('click', (event) => {
      event.preventDefault?.();
      if (preview.src) {
        openImageLightbox({
          src: preview.src,
          title: name,
          opener: open,
          mount: this.root,
          actions: [{ label: 'Open in Cast', icon: 'cast', onClick: () => this.open(entity.id) }],
        });
      } else {
        this.open(entity.id);
      }
    });
    return { open, hasImage: Boolean(preview.src) };
  }

  linkedChip(box, chip, byId) {
    const entity = byId.get(chip.entity);
    if (!entity) {
      const node = button('', 'Open on the Cast page', () => this.open(chip.entity), 'h3cc-chip');
      node.append(el('span', 'h3cc-chip-text', chip.text));
      return node;
    }
    const { open, hasImage } = this.entityTileButton(box, entity, { isPlace: entity.kind === 'place' });
    const node = el('span', `h3cc-chip linked${entity.kind === 'place' ? ' is-place' : ''}${hasImage ? ' has-image' : ' no-image'}`);
    node.dataset.entity = entity.id;
    node.append(open);
    return node;
  }

  unlinkedChip(chip, bible, boxId) {
    const node = el('span', 'h3cc-chip unlinked');
    const link = el('select', 'h3ct-select');
    link.setAttribute('aria-label', `Link ${chip.label} to an entity`);
    const entities = Array.isArray(bible?.entities) ? bible.entities : [];
    link.append(option('', 'Link…'), ...entities.map((entity) => option(entity.id, entity.name)),
      option('new', 'New entity from this line'));
    link.disabled = this.busy;
    link.addEventListener('change', () => {
      if (link.value) this.change({action: 'apply', bible, links: {[boxId]: {[chip.label]: link.value}}});
    });
    node.append(el('span', 'h3cc-chip-text', chip.text), link);
    return node;
  }

  scheduledChip(box, id, chip, byId) {
    const entity = byId instanceof Map && typeof byId.get(id) === 'object'
      ? byId.get(id)
      : (this.editor.state?.bible?.entities ?? []).find((item) => item.id === id) ?? { id, name: byId?.get?.(id) ?? id, kind: 'character', pictures: [] };
    const name = entity.name;
    const isPlace = box.schedule?.place === id;
    const { open, hasImage } = this.entityTileButton(box, entity, { isPlace, caption: name });
    const node = el('span', `h3cc-chip scheduled${isPlace ? ' is-place' : ''}${hasImage ? ' has-image' : ' no-image'}`);
    node.dataset.entity = id;
    const remove = el('button', 'h3cc-tile-remove h3cc-chip-remove');
    remove.type = 'button';
    decorateIcon(remove, 'close', `Remove ${name}`);
    remove.title = 'Remove from clip';
    remove.dataset.key = `schedule-remove-${id}`;
    remove.disabled = this.busy;
    remove.addEventListener('click', (event) => {
      event.preventDefault?.();
      event.stopPropagation?.();
      this.saveSchedule(box.id, scheduleWithout(box.schedule, id));
    });
    node.append(open, remove);
    return node;
  }

  // Inline + tile (Clip Inspector strip) or compact button (PromptForm footer), opening the Cast thumbnail popover.
  scheduleAdd(box, { tile = false } = {}) {
    ensureStyle();
    const add = el('button', tile ? 'h3cc-tile-add' : 'h3ct-button h3cc-add-btn');
    add.type = 'button';
    add.dataset.key = 'schedule-add';
    decorateIcon(add, 'plus', 'Add from Cast', { text: !tile });
    add.title = 'Add from Cast';
    add.setAttribute('aria-haspopup', 'dialog');
    const isExpanded = Boolean(this.activePopover && this.activePopover.mode === 'cast'
      && this.activePopover.triggerKey === 'schedule-add' && this.activePopover.boxId === box?.id);
    add.setAttribute('aria-expanded', String(isExpanded));
    add.disabled = this.busy;
    add.addEventListener('click', (event) => {
      event.preventDefault?.();
      event.stopPropagation?.();
      this.toggleEntityPopover({ mode: 'cast', box, trigger: add, requireCastLink: !tile });
    });
    return add;
  }

  schedulePlace(box) {
    ensureStyle();
    const entities = Array.isArray(this.editor.state.bible?.entities) ? this.editor.state.bible.entities : [];
    const currentPlace = entities.find((entity) => entity.kind === 'place' && entity.id === box.schedule?.place) ?? null;
    const preview = currentPlace ? this.entityPreview(currentPlace, box.id) : { src: null };

    const wrap = el('span', `h3cc-place-wrap${currentPlace ? ' has-place' : ''}`);
    const trigger = el('button', 'h3cc-place-btn');
    trigger.type = 'button';
    trigger.dataset.key = 'schedule-place';
    trigger.setAttribute('aria-haspopup', 'dialog');
    const isExpanded = Boolean(this.activePopover && this.activePopover.mode === 'place'
      && this.activePopover.triggerKey === 'schedule-place' && this.activePopover.boxId === box?.id);
    trigger.setAttribute('aria-expanded', String(isExpanded));
    trigger.title = currentPlace ? `${currentPlace.name} · Change clip place` : 'Choose where this clip takes place';
    trigger.disabled = this.busy;

    const thumb = el('span', 'h3cc-place-thumb');
    thumb.setAttribute('aria-hidden', 'true');
    if (preview.src) {
      const img = el('img');
      img.src = preview.src;
      img.alt = '';
      img.loading = 'lazy';
      img.draggable = false;
      img.addEventListener('error', () => img.replaceWith(icon('marker')));
      thumb.append(img);
    } else {
      thumb.append(icon('marker'));
    }
    const label = el('span', 'h3cc-place-name', currentPlace ? currentPlace.name : 'Set place…');
    const chev = el('span', 'h3cc-place-chevron');
    chev.setAttribute('aria-hidden', 'true');
    chev.append(icon('chevron'));
    trigger.append(thumb, label, chev);
    setAccessibleLabel(trigger, { description: 'Where this clip takes place' });
    trigger.addEventListener('click', (event) => {
      event.preventDefault?.();
      event.stopPropagation?.();
      this.toggleEntityPopover({ mode: 'place', box, trigger });
    });
    wrap.append(trigger);

    if (currentPlace) {
      const clear = el('button', 'h3cc-place-clear');
      clear.type = 'button';
      decorateIcon(clear, 'close', `Clear place ${currentPlace.name}`);
      clear.title = 'Clear place';
      clear.dataset.key = 'schedule-place-clear';
      clear.disabled = this.busy;
      clear.addEventListener('click', (event) => {
        event.preventDefault?.();
        event.stopPropagation?.();
        this.closePopover();
        this.saveSchedule(box.id, { ...box.schedule, place: null });
      });
      wrap.append(clear);
    }

    const node = el('div', 'h3cc-chip-field h3cc-place-row');
    node.append(el('span', 'h3ct-label', 'Place'), wrap);
    return node;
  }

  render() {
    this._syncAiBar();
    const active = this.root.contains(document.activeElement) ? document.activeElement : null;
    const focused = active?.dataset.key ?? null;
    const range = active && typeof active.selectionStart === 'number' ? [active.selectionStart, active.selectionEnd] : null;
    const bible = this.editor.state.bible ?? null;
    setText(this.noteEl, this.note);
    this.noteEl.hidden = !this.note;
    this.fieldset.disabled = this.busy || this.aiBusy;
    this.castAssist?.beginRender();
    const parts = [];
    const addActions = el('div', 'h3cc-actions');
    addActions.append(button('+ Add entity', 'Add a character, place, or prop to Cast', () => this.addEntity(), 'h3ct-primary'));
    const importBtn = button(
      this.importPickerOpen ? 'Close Library' : 'Import from Library',
      'Import saved characters, places, or props from the workspace Cast library',
      () => (this.importPickerOpen ? this.closeImportPicker() : this.openImportPicker()),
    );
    importBtn.dataset.key = 'import-from-library';
    importBtn.setAttribute('aria-expanded', String(Boolean(this.importPickerOpen)));
    addActions.append(importBtn);
    if (!bible || !(bible.entities ?? []).length) {
      parts.push(el('p', 'h3cc-intro', EMPTY_CAST));
      parts.push(this.styleRow(bible ?? {entities: [], next: 1}));
      parts.push(addActions);
      if (this.importPickerOpen) parts.push(this.importPicker());
    } else {
      const entities = bible.entities ?? [];
      if (!entities.some((item) => item.id === this.selectedId)) this.selectedId = entities[0]?.id ?? null;
      const selected = entities.find((item) => item.id === this.selectedId);
      parts.push(this.styleRow(bible), addActions);
      if (this.importPickerOpen) parts.push(this.importPicker());
      parts.push(this.list(bible));
      if (selected) parts.push(this.detail(selected, bible));
    }
    // The controls' listeners hold the state they were drawn from; while it is the same, equal markup keeps them.
    const stashedBarParent = this.castAssist?.stashBarForDiff() ?? null;
    const drawn = parts.filter(Boolean);
    const from = [
      this.editor.state,
      bible,
      this.view,
      this.importPickerOpen,
      this.importLoading,
      this.importError,
      this.importQuery,
      this.importKind,
      this.importAssets,
      this.importSelected.size,
    ];
    if (from.every((item, index) => item === this.drawnFrom?.[index]) && drawsSame(this.fieldset, drawn)) {
      this.castAssist?.restoreStashedBar(stashedBarParent);
      this.editor.renderCastChips();
      return;
    }
    this.drawnFrom = from;
    this.fieldset.replaceChildren(...drawn);
    this.castAssist?.commitRender();
    const again = focused && [...this.fieldset.querySelectorAll('[data-key]')].find((node) => node.dataset.key === focused);
    if (again && !this.busy && !this.aiBusy) {
      again.focus();
      if (range && typeof again.setSelectionRange === 'function') again.setSelectionRange(...range);
    }
    this.editor.renderCastChips();
  }

  thumbnail(picture) {
    const ref = this.pictures().find((item) => item.name === picture);
    if (!ref?.preview) return el('span', 'h3cc-mark', '◇');
    const image = el('img', 'h3cc-thumb');
    image.alt = '';
    image.src = ref.preview;
    return image;
  }

  list(bible) {
    const list = el('div', 'h3cc-list');
    for (const row of castRows(bible, this.view, this.editor.state.boxes)) {
      const item = button('', `Show ${row.name}`, () => {
        this.selectedId = row.id;
        this.replacing = null;
        this.addingPicture = false;
        this.choosingLook = null;
        this.render();
      }, 'h3cc-row');
      item.dataset.entity = row.id;
      item.setAttribute('aria-pressed', String(row.id === this.selectedId));
      const meta = el('span', 'h3cc-meta');
      meta.append(el('span', 'h3cc-kind', row.kind));
      if (row.boxes) meta.append(el('span', 'h3cc-where', `${/[,–]/.test(row.boxes) ? 'clips' : 'clip'} ${row.boxes}`));
      if (row.looks > 1) meta.append(el('span', 'h3cc-looks', `${row.looks} looks`));
      item.append(this.thumbnail(row.picture), el('span', 'h3cc-name', row.name), meta);
      list.append(item);
    }
    return list;
  }

  styleRow(bible) {
    const [text, apply] = this.draft('bible|style', bible?.style?.look ?? '', 2, 'Style of every clip',
      (value) => this.change({action: 'apply', bible: withStyle(this.editor.state.bible ?? {entities: [], next: 1}, value)},
        {clear: ['bible|style'], note: STYLE_SAVED}), 'style-apply', SAVE_TITLE);
    text.placeholder = 'The look every clip shares, such as the medium, light and colour';
    const row = el('div', 'h3cc-field h3cc-bible-style');
    const head = el('div', 'h3cc-field-head');
    head.append(el('span', 'h3ct-label', 'Visual style'));
    this.castAssist?.attach(row, head, text, {
      id: 'cast_style',
      fieldKey: 'cast_style',
      label: 'visual style',
      itemLabel: 'Visual style',
    });
    row.append(head, text, apply);
    return row;
  }

  // A text control that keeps its draft across renders; Esc puts the saved text back.
  draft(key, saved, rows, label, onApply, applyKey, title = SAVE_TITLE) {
    const area = el('textarea', 'h3ct-text');
    area.rows = rows;
    area.dataset.key = key.split('|')[1];
    area.setAttribute('aria-label', label);
    area.value = this.drafts.get(key) ?? saved;
    const apply = button('Save', title, () => onApply(area.value), 'h3ct-primary');
    apply.dataset.key = applyKey;
    apply.hidden = area.value === saved;
    area.addEventListener('input', () => {
      if (area.value === saved) this.drafts.delete(key);
      else this.drafts.set(key, area.value);
      apply.hidden = area.value === saved;
    });
    area.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      this.drafts.delete(key);
      area.value = saved;
      apply.hidden = true;
    });
    return [area, apply];
  }

  // The picture of the look from box `at`, or the hint when its boxes keep another one, and the picker to choose it.
  lookPicture(entity, look, at, images) {
    const boxes = this.editor.state.boxes;
    const ti = tracks.enabled(this.editor.state) ? tracks.buildIndex(this.editor.state) : null;
    const shown = look.pictures?.[0] ?? '';
    const part = el('div', 'h3cc-pictures h3cc-look-picture');
    if (shown) part.append(referenceChip(images.find((ref) => ref.name === shown) ?? {name: shown, missing: true}));
    else if (picturesAt(entity, boxes, at - 1, ti).length) {
      part.append(el('span', 'h3cc-hint', `No picture: these clips keep ${entity.name}'s picture and say the change in words.`));
    }
    const choose = button('Picture…', 'Choose the picture that shows this look', () => {
      this.choosingLook = this.choosingLook === look.from ? null : look.from;
      this.render();
    });
    choose.dataset.key = `look-picture:${look.from}`;
    part.append(choose);
    if (this.choosingLook !== look.from) return [part];
    const picker = el('div', 'h3cc-picker');
    fillPicturePicker(picker, {value: shown, refs: images, none: true, label: `Picture for the look from clip ${at}`},
      (value) => {
        this.choosingLook = null;
        if (value !== shown) this.applyEntity(withLookPicture(entity, look.from, value, boxes, ti));
        else this.render();
      });
    const upload = this.uploadInto('Upload a picture into the Timeline and make it the picture of this look', (slot) => {
      this.choosingLook = null;
      const now = this.entityNow(entity.id);
      const liveTi = tracks.enabled(this.editor.state) ? tracks.buildIndex(this.editor.state) : null;
      return now?.looks.some((item) => item.from === look.from)
        ? this.applyEntity(withLookPicture(now, look.from, slot, this.editor.state.boxes, liveTi)) : false;
    });
    return [part, picker, upload];
  }

  entityNow(id) {
    return this.editor.state.bible?.entities?.find((item) => item.id === id);
  }

  // Upload… after a picture picker: the uploaded picture rides in the bible edit `edit(slot)` makes, and leaves again
  // when that edit doesn't land.
  uploadInto(title, edit) {
    const row = el('div', 'h3cc-actions h3cc-upload');
    row.append(button('Upload…', title, () => this.editor.pictures.addTo(edit, (text) => {
      if (!text) return;
      this.note = text;
      this.render();
    })));
    return row;
  }

  // The entity's pins, newest first; a pin whose box is gone, or that is past its box's end, has no effect.
  pinList(entity) {
    const boxes = this.editor.state.boxes;
    const list = el('div', 'h3cc-field h3cc-pins');
    list.append(el('span', 'h3ct-label', 'Pinned moments'));
    for (const pin of [...entity.pins ?? []].reverse()) {
      const at = numberOf(boxes, pin.box);
      const lost = !at || pin.frame >= boxes[at - 1].frames;
      const remove = button('Remove', 'Remove this pinned moment', () => this.applyEntity(withoutPin(entity, pin)));
      remove.dataset.key = `pin-remove:${pin.box}:${pin.frame}`;
      const row = el('div', 'h3cc-actions h3cc-pin');
      row.append(el('span', null, `Clip ${at || 'missing'} · ${model.seconds(pin.frame)} s${lost ? ' · has no effect' : ''}`),
        remove);
      list.append(row);
    }
    if (!entity.pins?.length) {
      list.append(el('span', 'h3cc-hint', 'None yet. Pause a clip’s take in the Studio and use Pin for… to remember '
        + `how ${entity.name} looks there.`));
    }
    return list;
  }

  // The clip's length in seconds, from its upload or asked once per file; null until it is known.
  clipLength(file) {
    const key = fileKey(file);
    if (!this.lengths.has(key)) {
      this.lengths.set(key, null);
      this.editor.host.audioInfo?.(file)?.then((info) => {
        if (!Number.isFinite(info?.duration)) return;
        this.lengths.set(key, info.duration);
        this.render();
      }, () => {});
    }
    return this.lengths.get(key);
  }

  togglePlay(clip) {
    const same = this.playing?.slot === clip.slot;
    this.stopPlaying();
    if (!same) {
      const audio = new Audio(this.editor.host.viewUrl(clip.file));
      const playing = {slot: clip.slot, audio};
      const done = () => {
        if (this.playing !== playing) return;
        this.playing = null;
        this.render();
      };
      this.playing = playing;
      audio.addEventListener('ended', done);
      audio.play().catch(() => {
        if (this.playing === playing) this.note = `Could not play ${clip.file.filename}.`;
        done();
      });
    }
    this.render();
  }

  stopPlaying() {
    this.playing?.audio.pause();
    this.playing = null;
  }

  // A character's voice clip: Upload…, or a file dropped on the row; with a clip, its file name and length, Play,
  // Upload… to replace the file and Remove.
  voiceClipRow(entity) {
    const clip = voiceClipOf(this.editor.state, entity);
    const row = el('div', 'h3cc-field h3cc-voice-clip');
    const input = el('input');
    input.type = 'file';
    input.accept = 'audio/*';
    input.hidden = true;
    input.addEventListener('change', () => {
      const [file] = input.files ?? [];
      input.value = '';
      if (file) this.uploadClip(entity, file);
    });
    // ComfyUI loads a file dropped anywhere on the page, so the row keeps its drops to itself.
    row.addEventListener('dragover', (event) => {
      if (!event.dataTransfer?.types.includes('Files')) return;
      event.preventDefault();
      event.stopPropagation();
    });
    row.addEventListener('drop', (event) => {
      const [file] = event.dataTransfer?.files ?? [];
      if (!file) return;
      event.preventDefault();
      event.stopPropagation();
      this.uploadClip(entity, file);
    });
    const actions = el('div', 'h3cc-actions');
    const length = clip ? this.clipLength(clip.file) : null;
    if (clip) {
      const playing = this.playing?.slot === clip.slot;
      const play = button(playing ? 'Stop' : 'Play', playing ? 'Stop the voice clip' : `Play ${entity.name}’s voice clip`,
        () => this.togglePlay(clip));
      play.dataset.key = 'voice-clip-play';
      actions.append(el('span', 'h3cc-clip', length == null ? clip.file.filename
        : `${clip.file.filename} · ${length.toFixed(1)} s`), play);
    }
    const title = clip ? `Upload another file for ${entity.name}’s voice; the clips keep @${clip.slot}`
      : `Upload a recording of ${entity.name}’s voice, or drop one here; the clips where ${entity.name} speaks send it to H3`;
    const upload = button('Upload…', title, () => input.click());
    upload.dataset.key = 'voice-clip-upload';
    actions.append(upload);
    if (clip) {
      const remove = button('Remove', `Take ${entity.name}’s voice clip out of the Timeline`, () => this.removeClip(entity));
      remove.dataset.key = 'voice-clip-remove';
      actions.append(remove);
    }
    row.append(el('span', 'h3ct-label', 'Voice clip'), actions, input);
    if (length > LONG_CLIP_SECONDS) row.append(el('span', 'h3cc-hint', LONG_CLIP));
    return row;
  }

  detail(entity, bible) {
    const boxes = this.editor.state.boxes;
    const others = bible.entities.filter((item) => item.id !== entity.id);
    const section = el('section', 'h3cc-detail');
    section.setAttribute('aria-label', entity.name);

    const name = el('input', 'h3ct-text');
    name.type = 'text';
    name.dataset.key = 'name';
    name.value = this.drafts.get(`${entity.id}|name`) ?? entity.name;
    name.addEventListener('input', () => this.drafts.set(`${entity.id}|name`, name.value));
    name.addEventListener('change', () => {
      if (name.value.trim() === entity.name) return;
      this.applyEntity({...structuredClone(entity), name: name.value.trim()}, {clear: [`${entity.id}|name`]});
    });
    name.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      this.drafts.delete(`${entity.id}|name`);
      name.value = entity.name;
    });
    const kind = el('select', 'h3ct-select');
    kind.dataset.key = 'kind';
    kind.append(...KINDS.map((value) => option(value, value)));
    kind.value = entity.kind;
    kind.addEventListener('change', () => this.setKind(entity, kind.value));
    const fields = el('div', 'h3cc-fields');
    fields.append(field('Name', name), field('Kind', kind));

    const images = this.pictures();
    const entityPictures = Array.isArray(entity.pictures) ? entity.pictures : [];
    const pictures = el('div', 'h3cc-pictures');
    for (const picture of entityPictures) {
      const ref = images.find((item) => item.name === picture) ?? { name: picture, missing: true };
      const previewUrl = ref.preview ?? (ref.mediaFile ? this.editor.host?.viewUrl?.(ref.mediaFile) : null);
      const tile = el('span', `h3cc-picture${previewUrl ? ' has-image' : ' no-image'}${ref.missing ? ' missing' : ''}`);
      tile.dataset.picture = picture;

      const openBtn = el('button', 'h3cc-pic-open');
      openBtn.type = 'button';
      const picTitle = ref.title ? `${entity.name} · @${picture} (${ref.title})` : `${entity.name} · @${picture}`;
      openBtn.title = previewUrl ? `${picTitle} · Click to preview` : `${picTitle} · Click to replace`;
      openBtn.setAttribute('aria-label', previewUrl ? `Preview @${picture}` : `Replace @${picture}`);
      if (previewUrl) {
        openBtn.setAttribute('aria-haspopup', 'dialog');
        const img = el('img', 'h3cc-pic-img');
        img.src = previewUrl;
        img.alt = '';
        img.loading = 'lazy';
        img.draggable = false;
        const makeFallback = () => {
          const fb = el('span', 'h3cc-pic-fallback');
          fb.setAttribute('aria-hidden', 'true');
          fb.append(icon('image'));
          return fb;
        };
        img.addEventListener('error', () => img.replaceWith(makeFallback()));
        openBtn.append(img);
      } else {
        const fb = el('span', 'h3cc-pic-fallback');
        fb.setAttribute('aria-hidden', 'true');
        fb.append(icon('image'));
        openBtn.append(fb);
      }
      const scrim = el('span', 'h3cc-pic-scrim');
      scrim.append(el('span', 'h3cc-pic-label', `@${picture}`));
      openBtn.append(scrim);
      openBtn.addEventListener('click', (event) => {
        event.preventDefault?.();
        if (previewUrl) {
          openImageLightbox({ src: previewUrl, title: picTitle, opener: openBtn, mount: this.root });
        } else {
          this.addingPicture = false;
          this.replacing = this.replacing === picture ? null : picture;
          this.render();
        }
      });

      const corner = el('span', 'h3cc-pic-actions');
      const replaceBtn = el('button', 'h3cc-pic-act');
      replaceBtn.type = 'button';
      decorateIcon(replaceBtn, 'upload', `Replace @${picture}`);
      replaceBtn.title = `Replace @${picture} with another picture`;
      replaceBtn.addEventListener('click', (event) => {
        event.preventDefault?.();
        event.stopPropagation?.();
        this.addingPicture = false;
        this.replacing = this.replacing === picture ? null : picture;
        this.render();
      });
      const removeBtn = el('button', 'h3cc-pic-act is-danger');
      removeBtn.type = 'button';
      decorateIcon(removeBtn, 'close', `Remove @${picture}`);
      removeBtn.title = `Remove @${picture} from ${entity.name}`;
      removeBtn.addEventListener('click', (event) => {
        event.preventDefault?.();
        event.stopPropagation?.();
        this.replacing = null;
        this.applyEntity({...structuredClone(entity), pictures: entityPictures.filter((slot) => slot !== picture)});
      });
      corner.append(replaceBtn, removeBtn);
      tile.append(openBtn, corner);
      pictures.append(tile);
    }
    const addPic = el('button', 'h3cc-pic-add');
    addPic.type = 'button';
    decorateIcon(addPic, 'plus', `Add picture for ${entity.name}`);
    addPic.title = `Assign a reference picture to ${entity.name}`;
    addPic.addEventListener('click', (event) => {
      event.preventDefault?.();
      this.replacing = null;
      this.addingPicture = !this.addingPicture;
      this.render();
    });
    pictures.append(addPic);
    const parts = [fields, field('Pictures', pictures)];
    if (entityPictures.includes(this.replacing)) {
      const from = this.replacing;
      const picker = el('div', 'h3cc-picker');
      fillPicturePicker(picker, {value: from, refs: images, none: false, label: `Replace @${from}`}, (value) => {
        this.replacing = null;
        if (value && value !== from) this.applyEntity(replacePicture(entity, from, value));
        else this.render();
      });
      parts.push(picker, this.uploadInto(`Upload a picture into the Timeline and use it instead of @${from}`,
        (slot) => {
          this.replacing = null;
          const now = this.entityNow(entity.id);
          return now?.pictures?.includes(from) ? this.applyEntity(replacePicture(now, from, slot)) : false;
        }));
    } else if (this.addingPicture) {
      const picker = el('div', 'h3cc-picker');
      fillPicturePicker(picker, {value: '', refs: images, none: false, label: `Add picture for ${entity.name}`}, (value) => {
        this.addingPicture = false;
        if (value && !entityPictures.includes(value)) {
          this.applyEntity({...structuredClone(entity), pictures: [...entityPictures, value]});
        } else {
          this.render();
        }
      });
      parts.push(picker, this.uploadInto(`Upload a picture into the Timeline and assign it to ${entity.name}`,
        (slot) => {
          this.addingPicture = false;
          const now = this.entityNow(entity.id);
          return now ? this.applyEntity({...structuredClone(now), pictures: [...new Set([...(now.pictures ?? []), slot])]}) : false;
        }));
    }

    const strip = el('div', 'h3cc-strip');
    strip.setAttribute('aria-label', `Where ${entity.name} appears`);
    const stripTrackIndex = tracks.enabled(this.editor.state) ? tracks.buildIndex(this.editor.state) : null;
    for (const cell of stripCells(entity, this.view, boxes, stripTrackIndex)) {
      const look = cell.look ? `look from clip ${numberOf(boxes, (entity.looks ?? [])[cell.look - 1]?.from)}` : 'description';
      const title = cell.look == null ? `Clip ${cell.number} · not scheduled` : `Clip ${cell.number} · ${look}`;
      const node = button(String(cell.number), title, () => this.editor.select(cell.number - 1), 'h3cc-cell');
      node.dataset.box = cell.box;
      node.dataset.look = cell.look == null ? '' : String(cell.look);
      node.classList.toggle('empty', cell.look == null);
      node.classList.toggle('selected', cell.number - 1 === this.editor.selected);
      if (cell.look != null) node.style.background = LOOK_COLORS[cell.look % LOOK_COLORS.length];
      strip.append(node);
    }
    parts.push(field('Clips', strip));

    const [description, applyDescription] = this.draft(`${entity.id}|description`, entity.description, 3,
      `${entity.name} description`, (text) => this.applyEntity({...structuredClone(entity), description: text},
        {clear: [`${entity.id}|description`]}), 'description-apply');
    const describe = el('div', 'h3cc-field');
    const describeHead = el('div', 'h3cc-field-head');
    describeHead.append(el('span', 'h3ct-label', 'Description'));
    this.castAssist?.attach(describe, describeHead, description, {
      id: `${entity.id}:cast_description`,
      fieldKey: 'cast_description',
      label: `${entity.name} description`,
      itemLabel: entity.name,
      entity,
    });
    describe.append(describeHead, description, applyDescription);
    const [voice, applyVoice] = this.draft(`${entity.id}|voice`, entity.voice ?? '', 1, `${entity.name} voice`,
      (text) => this.applyEntity(withVoice(entity, text), {clear: [`${entity.id}|voice`], note: VOICE_SAVED}),
      'voice-apply', SAVE_TITLE);
    voice.placeholder = 'How they sound when they speak';
    const speaks = el('div', 'h3cc-field');
    const speaksHead = el('div', 'h3cc-field-head');
    speaksHead.append(el('span', 'h3ct-label', 'Voice'));
    this.castAssist?.attach(speaks, speaksHead, voice, {
      id: `${entity.id}:cast_voice`,
      fieldKey: 'cast_voice',
      label: `${entity.name} voice`,
      itemLabel: entity.name,
      entity,
    });
    speaks.append(speaksHead, voice, applyVoice);
    parts.push(describe, speaks);
    if (entity.kind === 'character') parts.push(this.voiceClipRow(entity));

    for (const look of (entity.looks ?? [])) {
      const row = el('div', 'h3cc-look');
      row.dataset.lookBox = look.from;
      const where = el('select', 'h3ct-select');
      where.dataset.key = `look-box:${look.from}`;
      where.setAttribute('aria-label', 'Look starts at');
      const at = numberOf(boxes, look.from);
      if (!at) where.append(option('', 'clip missing'));
      boxes.forEach((box, index) => {
        const choice = option(box.id, `From clip ${index + 1}`);
        choice.disabled = box.id !== look.from && (entity.looks ?? []).some((other) => other.from === box.id);
        where.append(choice);
      });
      where.value = at ? look.from : '';
      where.addEventListener('change', () => {
        if (where.value && where.value !== look.from) {
          this.applyEntity(withLook(withoutLook(entity, look.from), where.value, look.description, boxes, look.pictures));
        }
      });
      const key = `${entity.id}|look:${look.from}`;
      const [text, apply] = this.draft(key, look.description, 2, `Look from clip ${at || 'missing'}`,
        (value) => this.applyEntity(withLook(entity, look.from, value, boxes), {clear: [key]}), `look-apply:${look.from}`);
      const actions = el('div', 'h3cc-actions');
      actions.append(where, apply);
      this.castAssist?.attach(row, actions, text, {
        id: `${entity.id}:cast_look:${look.from}`,
        fieldKey: 'cast_look',
        label: `${entity.name} look from clip ${at || 'missing'}`,
        itemLabel: entity.name,
        entity,
        look,
      });
      actions.append(button('Delete', 'Delete this look; existing clip prompts stay unchanged',
        () => this.applyEntity(withoutLook(entity, look.from))));
      row.append(actions, text);
      if (at) row.append(...this.lookPicture(entity, look, at, images));
      parts.push(row);
    }
    const index = this.editor.selected;
    const box = boxes[index];
    const addLook = button(`+ Look from clip ${index + 1}`, 'Start a look at the selected clip, from the wording in force there',
      () => this.applyEntity(withLook(entity, box.id, this.wordingAt(entity, index), boxes)));
    addLook.disabled = !box || (entity.looks ?? []).some((look) => look.from === box.id);
    parts.push(addLook);
    parts.push(this.pinList(entity));

    const merge = el('select', 'h3ct-select');
    merge.dataset.key = 'merge';
    merge.setAttribute('aria-label', `Merge ${entity.name} into another entity`);
    merge.append(option('', 'Merge into…'), ...others.map((other) => option(other.id, other.name)));
    merge.disabled = !others.length;
    merge.addEventListener('change', () => { if (merge.value) this.merge(entity, merge.value); });
    const actions = el('div', 'h3cc-actions');
    const saveToLib = button(
      'Save to Library',
      `Save ${entity.name}, its reference pictures, and voice clip to the workspace Cast library`,
      () => this.saveEntityToLibrary(entity),
    );
    saveToLib.dataset.key = 'save-to-library';
    actions.append(saveToLib, merge, button('Delete entity', `Delete ${entity.name}; its subjects become unlinked and no prompt changes`,
      () => this.remove(entity)));
    parts.push(actions);
    section.append(...parts);
    return section;
  }

  _castLibraryFetch() {
    return this.editor.host?.castLibraryFetch ?? this.editor.host?.fetch ?? globalThis.fetch;
  }

  async saveEntityToLibrary(entity) {
    if (!entity || this.busy || this.aiBusy || this.editor.readOnly?.length) return false;
    this.busy = true;
    this.note = `Saving “${entity.name}” to Workspace Cast Library…`;
    this.render();
    try {
      const sourceProjectId = typeof this.editor.host?.projectId === 'function'
        ? (this.editor.host.projectId() ?? '')
        : (this.editor.host?.projectId ?? '');
      const res = await saveCastAsset(this._castLibraryFetch(), {
        timeline: this.editor.state,
        entity_id: entity.id,
        source_project_id: String(sourceProjectId || ''),
      });
      const summary = formatCastAssetMediaSummary(res?.asset);
      this.note = `Saved “${res?.asset?.name || entity.name}” to Workspace Cast Library (${summary}).`;
      return true;
    } catch (error) {
      this.note = formatUserError(error, 'Could not save Cast entity to workspace library.');
      return false;
    } finally {
      this.busy = false;
      this.render();
    }
  }

  async openImportPicker() {
    if (this.busy || this.aiBusy || this.editor.readOnly?.length) return;
    this.importPickerOpen = true;
    this.importSelected = new Set();
    this.importFailedThumbs = new Set();
    this.importError = '';
    this.render();
    this.root.querySelector?.('[data-key="cast-library-search"]')?.focus?.();
    await this.loadImportAssets();
  }

  closeImportPicker({restoreFocus = false} = {}) {
    if (this.importSearchTimer) {
      clearTimeout(this.importSearchTimer);
      this.importSearchTimer = null;
    }
    this.importLoadSeq += 1;
    this.importPickerOpen = false;
    this.importSelected = new Set();
    this.importFailedThumbs = new Set();
    this.importError = '';
    this.importLoading = false;
    this.render();
    if (restoreFocus) {
      this.root.querySelector?.('[data-key="import-from-library"]')?.focus?.();
    }
  }

  async loadImportAssets({restoreFocusFrom = null} = {}) {
    if (this.importSearchTimer) {
      clearTimeout(this.importSearchTimer);
      this.importSearchTimer = null;
    }
    const seq = ++this.importLoadSeq;
    this.importLoading = true;
    this.importError = '';
    this.importFailedThumbs = new Set();
    this.render();
    try {
      const data = await fetchCastAssets(this._castLibraryFetch(), {
        q: this.importQuery,
        kind: this.importKind,
      });
      if (seq !== this.importLoadSeq) return;
      this.importAssets = Array.isArray(data?.assets) ? data.assets : [];
      const visibleIds = new Set(this.importAssets.map((a) => a.id));
      for (const id of [...this.importSelected]) {
        if (!visibleIds.has(id)) this.importSelected.delete(id);
      }
    } catch (error) {
      if (seq !== this.importLoadSeq) return;
      this.importError = formatUserError(error, 'Could not load workspace Cast library.');
      this.importAssets = [];
    } finally {
      if (seq === this.importLoadSeq) {
        this.importLoading = false;
        this.render();
        if (restoreFocusFrom && this.importPickerOpen && typeof document !== 'undefined') {
          const active = document.activeElement;
          if (!active || active === document.body || active === restoreFocusFrom) {
            const targetKey = this.importError ? 'cast-library-retry' : 'cast-library-search';
            this.root.querySelector?.(`[data-key="${targetKey}"]`)?.focus?.();
          }
        }
      }
    }
  }

  async importSelectedAssets(explicitIds = null) {
    const ids = Array.isArray(explicitIds) ? explicitIds : [...this.importSelected];
    if (!ids.length || this.busy || this.aiBusy || this.editor.readOnly?.length) return false;
    const before = this.editor.state;
    this.busy = true;
    this.note = `Importing ${ids.length === 1 ? 'Cast asset' : `${ids.length} Cast assets`} from Workspace Library…`;
    this.render();
    try {
      const res = await importCastAssets(this._castLibraryFetch(), {
        assetIds: ids,
        timeline: before,
      });
      const now = this.editor.state;
      if (now !== before) {
        this.note = STALE;
        return false;
      }
      if (res?.bible) now.bible = res.bible;
      if (Array.isArray(res?.pictures)) now.pictures = res.pictures;
      if (Array.isArray(res?.voice_clips)) now.voice_clips = res.voice_clips;
      this.viewSignature = null;
      this.importPickerOpen = false;
      this.importSelected = new Set();
      this.importFailedThumbs = new Set();
      if (res?.imported?.[0]?.entity_id) this.selectedId = res.imported[0].entity_id;
      this.note = formatImportSummary(res?.imported);
      this.editor.commit();
      this.editor.renderRefmods?.();
      this.editor.host?.undoStep?.();
      return true;
    } catch (error) {
      this.note = formatUserError(error, 'Could not import Cast assets from workspace library.');
      return false;
    } finally {
      this.busy = false;
      this.render();
    }
  }

  importPicker() {
    const panel = el('section', 'h3cc-library-picker');
    panel.setAttribute('aria-label', 'Import from Workspace Cast Library');
    panel.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        this.closeImportPicker({restoreFocus: true});
      }
    });

    const head = el('div', 'h3cc-library-head');
    head.append(el('span', 'h3cc-library-title', 'Import from Workspace Cast Library'));
    const closeBtn = button('Cancel', 'Close workspace Cast library picker', () => this.closeImportPicker({restoreFocus: true}));
    closeBtn.dataset.key = 'cast-library-cancel';
    head.append(closeBtn);

    const controls = el('div', 'h3cc-library-controls');
    const search = el('input', 'h3ct-text');
    search.type = 'search';
    search.dataset.key = 'cast-library-search';
    search.placeholder = 'Search saved characters, places, props…';
    search.setAttribute('aria-label', 'Search workspace Cast library');
    search.value = this.importQuery;
    search.addEventListener('input', () => {
      this.importQuery = search.value;
      if (this.importSearchTimer) clearTimeout(this.importSearchTimer);
      this.importSearchTimer = setTimeout(() => {
        this.importSearchTimer = null;
        this.loadImportAssets();
      }, 160);
    });
    const kindSelect = el('select', 'h3ct-select');
    kindSelect.dataset.key = 'cast-library-kind';
    kindSelect.setAttribute('aria-label', 'Filter workspace Cast library by kind');
    kindSelect.append(
      option('', 'All kinds'),
      option('character', 'Characters'),
      option('place', 'Places'),
      option('prop', 'Props'),
    );
    kindSelect.value = this.importKind;
    kindSelect.addEventListener('change', () => {
      this.importKind = kindSelect.value;
      this.loadImportAssets();
    });
    controls.append(search, kindSelect);
    panel.append(head, controls);

    if (this.importError) {
      const errBox = el('div', 'h3cc-library-error');
      errBox.setAttribute('role', 'alert');
      errBox.append(el('p', 'h3cc-library-error-msg', this.importError));
      const retryBtn = button('Retry', 'Retry loading workspace Cast assets', () => {
        if (this.importLoading) return;
        this.loadImportAssets({restoreFocusFrom: retryBtn});
      });
      retryBtn.dataset.key = 'cast-library-retry';
      retryBtn.disabled = Boolean(this.importLoading);
      errBox.append(retryBtn);
      panel.append(errBox);
      return panel;
    }
    if (this.importLoading) {
      panel.append(el('p', 'h3cc-library-empty', 'Loading workspace Cast assets…'));
      return panel;
    }
    if (!this.importAssets.length) {
      panel.append(el('p', 'h3cc-library-empty',
        this.importQuery || this.importKind
          ? 'No saved Cast assets match this filter.'
          : 'No saved Cast assets yet. Save any character, place, or prop with “Save to Library”.'));
      return panel;
    }

    const list = el('div', 'h3cc-library-list');
    for (const asset of this.importAssets) {
      const checked = this.importSelected.has(asset.id);
      const row = el('label', `h3cc-library-item${checked ? ' is-selected' : ''}`);
      row.dataset.assetId = asset.id;
      const checkbox = el('input');
      checkbox.type = 'checkbox';
      checkbox.checked = checked;
      checkbox.dataset.key = `cast-library-select:${asset.id}`;
      checkbox.setAttribute('aria-label', `Select ${asset.name}`);
      checkbox.addEventListener('change', () => {
        if (checkbox.checked) this.importSelected.add(asset.id);
        else this.importSelected.delete(asset.id);
        this.render();
      });

      const firstPic = Array.isArray(asset.pictures) ? asset.pictures[0] : null;
      const thumbUrl = firstPic?.media_url || (firstPic?.filename ? castAssetMediaUrl(asset.id, firstPic.filename) : '');
      let thumb;
      if (thumbUrl && !this.importFailedThumbs.has(thumbUrl)) {
        thumb = el('img', 'h3cc-library-thumb');
        thumb.alt = '';
        thumb.loading = 'lazy';
        let failed = false;
        thumb.addEventListener('error', () => {
          if (failed) return;
          failed = true;
          this.importFailedThumbs.add(thumbUrl);
          if (!thumb.parentNode) return;
          const fallback = el('span', 'h3cc-mark', '◇');
          fallback.setAttribute('aria-hidden', 'true');
          if (typeof thumb.replaceWith === 'function') thumb.replaceWith(fallback);
          else thumb.parentNode.replaceChild(fallback, thumb);
        }, {once: true});
        thumb.src = thumbUrl;
      } else {
        thumb = el('span', 'h3cc-mark', '◇');
        thumb.setAttribute('aria-hidden', 'true');
      }

      const info = el('div', 'h3cc-library-info');
      const nameRow = el('div', 'h3cc-library-name-row');
      nameRow.append(
        el('span', 'h3cc-name', asset.name),
        el('span', 'h3cc-library-kind', asset.kind || 'character'),
        el('span', 'h3cc-meta', formatCastAssetMediaSummary(asset)),
      );
      info.append(nameRow);
      if (asset.description) info.append(el('span', 'h3cc-library-desc', asset.description));
      if (Array.isArray(asset.tags) && asset.tags.length) {
        const tagsWrap = el('div', 'h3cc-library-tags');
        for (const tag of asset.tags) tagsWrap.append(el('span', 'h3cc-library-tag', tag));
        info.append(tagsWrap);
      }
      row.append(checkbox, thumb, info);
      list.append(row);
    }

    const foot = el('div', 'h3cc-library-foot');
    const count = this.importSelected.size;
    foot.append(el('span', 'h3cc-meta', count ? `${count} selected` : 'Select one or more assets to import'));
    const confirmBtn = button(
      count > 1 ? `Import ${count} assets` : 'Import selected',
      'Copy selected Cast assets into this project with fresh IDs and unused media slots',
      () => this.importSelectedAssets(),
      'h3ct-primary',
    );
    confirmBtn.dataset.key = 'cast-library-import-confirm';
    confirmBtn.disabled = count === 0;
    foot.append(confirmBtn);

    panel.append(list, foot);
    return panel;
  }
}
