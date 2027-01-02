// Contextual Patch Inspector mounted in Studio's right Inspector drawer when inspecting a clip patch
// (`Studio.inspect({ kind: 'patch', boxId, patchId })`).
// Exposes clean extension registries (`registerAudioMode`, `registerKindSection`) so Milestone 2 cleanly plugs in
// audio-only modes (`mute`, `duck`, `ai_audio_only`) and `keyframe_chunk` without rewriting the inspector shell.
import {decorateIcon, icon, setIconLabel} from './h3c_icons.mjs?v=9c4c93a4ede6';
import * as model from './h3c_timeline_model.mjs?v=8d5e03757ae6';
import * as tracks from './h3c_tracks.mjs?v=9ff01949afc2';
import {MAX_TAKES, TakesPanel} from './h3c_takes.mjs?v=7faba510e157';
import {parseJSON} from './h3c_project.mjs?v=13b1a5354f5a';
import {ensureFocusStyle, setAccessibleLabel, setText} from './h3c_dom.mjs?v=59dbfd6fe908';
import {captureFocusOrigin, restoreFocus} from './h3c_focus.mjs?v=6ff91d818c20';
import {ensureThemeStyle} from './h3c_theme.mjs?v=51de5e61ad5a';
import {createModalFocusManager, getActiveModalLayers} from './h3c_focus_trap.mjs?v=b350e23a78be';
import {historyShortcut, markCommittedNumberInput} from './h3c_history.mjs?v=357d9cc23bca';
import {OPTIONAL_SOCKET_COPY, formatUnwiredSocketGuidance, formatUserError, missingSocketFromError} from './h3c_copy.mjs?v=57ebc74834cd';
import {normalizeVisualBoxes} from './h3c_stage_annotations.mjs?v=84af68d3bbc0';
import {bindLabeledControl} from './h3c_a11y.mjs?v=07682f0adb7b';

const STYLE_ID = 'h3c-patch-inspector-style';
const CSS = `
.h3cp-root { display: flex; flex-direction: column; gap: 10px; min-width: 0; font-size: 13px; color: #dfe3ea; }
.h3cp-root[hidden], .h3cp-root [hidden] { display: none !important; }
.h3cp-header { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.h3cp-topbar { display: flex; align-items: center; gap: 6px; min-width: 0; }
.h3cp-back-btn { flex: 0 0 auto; font-size: 12px !important; min-height: 28px; }
.h3cp-actions { margin-left: auto; display: inline-flex; align-items: center; gap: 2px; flex: 0 0 auto; }
.h3cp-bypass-btn[aria-pressed="true"] { color: #f6e3bf !important; background: #3b2d18 !important; border-color: #d9a04a !important; }
.h3cp-delete-btn:hover:not(:disabled) { color: #ff8a80 !important; background: rgba(255,138,128,.12) !important; }
.h3cp-head { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.h3cp-range { font-size: 12px; color: #c3cad4; font-variant-numeric: tabular-nums; line-height: 1.4; }
.h3cp-stale-banner { display: flex; flex-direction: column; gap: 8px; padding: 8px 10px; border-radius: 6px;
  background: #332615; border: 1px solid #d9a04a88; color: #f6e3bf; font-size: 12px; line-height: 1.45; }
.h3cp-stale-banner p { margin: 0; }
.h3cp-stale-banner .h3ct-button { align-self: flex-start; }
.h3cp-mode-switcher { display: grid; grid-template-columns: repeat(auto-fit, minmax(0, 1fr)); gap: 2px;
  padding: 2px; border-radius: 7px; background: #1d2027; border: 1px solid #343a46; }
.h3cx-studio .h3cp-mode-switcher .h3ct-button,
.h3cp-mode-switcher .h3ct-button { justify-content: center; gap: 5px; min-height: 30px; padding: 4px 6px !important;
  border: 1px solid transparent; border-radius: 5px; background: transparent; color: #aab1bd; font-size: 12px;
  font-weight: 500; white-space: nowrap; }
.h3cx-studio .h3cp-mode-switcher .h3ct-button:hover:not(:disabled),
.h3cp-mode-switcher .h3ct-button:hover:not(:disabled) { color: #e8ecf2; background: #ffffff0d; border-color: transparent; }
.h3cx-studio .h3cp-mode-switcher .h3ct-button[aria-pressed="true"],
.h3cp-mode-switcher .h3ct-button[aria-pressed="true"] { background: #2a3a55; border-color: #5b84c9; color: #e3edff; }
.h3cp-tabs { display: flex; flex-wrap: nowrap; gap: 0; border-bottom: 1px solid #434b58; margin: 0 !important; }
.h3cp-tabs [role="tab"] { flex: 1 1 0; justify-content: center; gap: 5px; min-height: 36px; padding: 6px 8px !important;
  border: 0; border-bottom: 2px solid transparent; border-radius: 0; background: transparent; color: #aab1bd;
  font-size: 12px; font-weight: 500; white-space: nowrap; font-variant-numeric: tabular-nums; cursor: pointer; }
.h3cp-tabs [role="tab"]:hover:not([aria-selected="true"]) { color: #e8ecf2; background: #ffffff08; }
.h3cp-tabs [role="tab"][aria-selected="true"] { border-bottom-color: #9dbef1; color: #d6e5ff; background: #293342; }
.h3cp-tabpanel { display: flex; flex-direction: column; gap: 12px; min-width: 0; }
.h3cp-group { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.h3cp-group-sep { padding-top: 10px; border-top: 1px solid #2c313c; }
.h3cp-group-title { margin: 0; font-size: 12px; font-weight: 600; color: #c9d1dd; }
.h3cp-section { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.h3cp-card { display: flex; flex-direction: column; gap: 8px; padding: 10px; background: #1d2027;
  border: 1px solid #343a46; border-radius: 6px; min-width: 0; }
.h3cp-row { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; min-width: 0; }
.h3cp-field { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.h3cp-field-inline { display: inline-flex; align-items: center; gap: 6px; min-width: 0; }
.h3cp-field-inline.h3c-checkbox-target { min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); gap: var(--h3c-target-gap, 4px); }
.h3cp-label { font-size: 12px; color: #aab1bd; }
.h3cp-prompt { width: 100%; min-height: 82px; resize: vertical; line-height: 1.5; }
.h3cp-refs-details { border: 0 !important; padding: 0 !important; margin: 0 !important; }
.h3cp-refs-summary { font-size: 12px; font-weight: 500; color: #aab1bd; cursor: pointer; user-select: none;
  padding: 2px 0; font-variant-numeric: tabular-nums; }
.h3cp-refs-summary:hover { color: #dfe3ea; }
.h3cp-chips { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; padding-top: 6px; }
.h3cp-chips .h3ct-button { font-size: 12px; min-height: 24px; padding: 2px 7px; }
.h3cp-chunk-chip { border-color: #5b8fe8; font-weight: 600; }
.h3cp-chunk-chip.loosened { opacity: .55; border-style: dashed; }
.h3cp-ai-assist { display: flex; flex-direction: column; gap: 7px; padding: 10px; background: #1d2027;
  border: 1px solid #343a46; border-radius: 6px; min-width: 0; }
.h3cp-ai-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; min-width: 0; }
.h3cp-ai-title { display: inline-flex; align-items: center; gap: 5px; font-size: 12px; font-weight: 600; color: #d6e5ff; white-space: nowrap; }
.h3cp-ai-title svg { width: 14px; height: 14px; color: #8fbcff; flex: 0 0 14px; }
.h3cp-vision-field { display: inline-flex; align-items: center; gap: 6px; min-width: 0; }
.h3cp-vision-field > span { font-size: 11px; color: #aab1bd; white-space: nowrap; }
.h3cx-inspector .h3cp-root select.h3cp-select-compact,
.h3cp-root select.h3cp-select-compact { width: auto; min-width: 0; flex: 0 0 auto; font-size: 12px; min-height: 26px; padding: 2px 6px; }
.h3cp-media-route { margin: 0; font-size: 11px; color: #8c95a6; line-height: 1.35; }
.h3cp-ai-history { display: flex; flex-direction: column; gap: 4px; max-height: 150px; overflow-y: auto; }
.h3cp-ai-turn { padding: 5px 8px; border-radius: 4px; font-size: 12px; line-height: 1.4; overflow-wrap: anywhere; }
.h3cp-ai-turn.user { background: rgba(91,143,232,.16); border-left: 2px solid #5b8fe8; }
.h3cp-ai-turn.assistant { background: rgba(255,255,255,.05); border-left: 2px solid #7ec699; }
.h3cp-ai-row { display: flex; align-items: center; gap: 6px; flex-wrap: nowrap; min-width: 0; }
.h3cx-inspector .h3cp-root input.h3cp-ai-input,
.h3cp-root input.h3cp-ai-input { flex: 1 1 auto; width: auto; min-width: 0; }
.h3cp-ai-ask { flex: 0 0 auto; white-space: nowrap; }
.h3cp-fade-wrap { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.h3cp-fade-row { display: flex; align-items: center; gap: 12px; flex-wrap: nowrap; min-width: 0; }
.h3cp-fade-item { display: inline-flex; align-items: center; gap: 5px; flex: 0 0 auto; white-space: nowrap; }
.h3cp-fade-item .h3cp-label { white-space: nowrap; }
.h3cx-inspector .h3cp-root input.h3cp-num,
.h3cp-root input.h3cp-num { width: 54px; min-width: 54px; flex: 0 0 54px; text-align: center; font-variant-numeric: tabular-nums; }
.h3cp-loosen-field { display: flex; align-items: flex-start; gap: 7px; font-size: 12px; line-height: 1.4; color: #c3cad4; cursor: pointer; }
.h3cp-loosen-field input[type="checkbox"] { margin: 2px 0 0; flex: 0 0 auto; }
.h3cp-render-grid { display: flex; align-items: center; gap: 6px 8px; flex-wrap: wrap; min-width: 0; }
.h3cx-inspector .h3cp-root select.h3cp-takes-select,
.h3cp-root select.h3cp-takes-select { width: 54px; min-width: 54px; flex: 0 0 54px; text-align: center; font-variant-numeric: tabular-nums; }
.h3cp-seed-group { display: inline-flex; align-items: center; gap: 4px; flex: 1 1 136px; min-width: 0; }
.h3cx-inspector .h3cp-root input.h3cp-seed,
.h3cp-root input.h3cp-seed { width: 0; flex: 1 1 88px; min-width: 82px; font-variant-numeric: tabular-nums; }
.h3cx-inspector .h3cp-root select.h3cp-seed-mode,
.h3cp-root select.h3cp-seed-mode { width: auto; flex: 0 1 auto; min-width: 96px; }
.h3cp-snapped { margin: 2px 0 0; font-size: 11px; color: #8c95a6; font-variant-numeric: tabular-nums; line-height: 1.4; }
.h3cp-note { margin: 0; font-size: 12px; color: #aab1bd; line-height: 1.4; overflow-wrap: anywhere; }
.h3cp-note.problem { color: #ff8a80; }
.h3cp-duck-row { display: flex; align-items: center; gap: 8px; flex-wrap: nowrap; min-width: 0; }
.h3cx-inspector .h3cp-root input.h3cp-duck-slider,
.h3cp-root input.h3cp-duck-slider { width: auto; flex: 1 1 96px; min-width: 68px; padding: 0; min-height: 24px; accent-color: var(--h3b-accent); }
.h3cp-duck-readout { font-size: 12px; font-weight: 600; font-variant-numeric: tabular-nums; color: #d6e5ff;
  min-width: 50px; text-align: right; white-space: nowrap; }
.h3cp-ticks-readout { margin: 0; font-size: 11px; color: #c9b5f2; font-variant-numeric: tabular-nums; }
.h3cp-kf-anchors { display: flex; flex-direction: column; gap: 6px; }
.h3cp-kf-anchor-list { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; }
.h3cp-kf-anchor-chip { font-size: 12px; min-height: 24px; padding: 2px 8px; font-variant-numeric: tabular-nums; }
.h3cp-kf-anchor-chip[aria-pressed="true"] { border-color: #5cc98f; background: rgba(92,201,143,.18); color: #e6fff0; font-weight: 600; }
.h3cp-kf-anchor-chip.has-image::after { content: ' •'; color: #5cc98f; }
.h3cp-kf-anchor-controls { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.h3cp-kf-head { display: flex; align-items: center; gap: 6px; flex-wrap: nowrap; min-width: 0; }
.h3cp-kf-label { font-size: 12px; font-weight: 500; color: #c3cad4; white-space: nowrap; font-variant-numeric: tabular-nums; }
.h3cp-kf-thumb-wrap { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.h3cp-kf-thumb { max-width: 168px; max-height: 96px; border-radius: 5px; border: 1px solid #3a414d; background: #0e1015; object-fit: contain; }
.h3cp-kf-prompt { width: 100%; min-height: 50px; resize: vertical; line-height: 1.45; }
.h3cp-kf-actions { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.h3cp-kf-file { display: none; }
.h3cp-takes-slot { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.h3cp-takes-empty { margin: 0; padding: 12px 10px; border: 1px dashed #343a46; border-radius: 6px;
  font-size: 12px; color: #8c95a6; line-height: 1.45; }
.h3cp-footer { position: sticky; bottom: 0; z-index: 2; display: flex; flex-direction: column; gap: 6px;
  padding: 10px 0 4px; margin-top: auto; background: #1a1c22; border-top: 1px solid #2c313c; }
.h3cx-studio .h3cp-root button.h3cp-render-btn,
.h3cx-studio .h3cp-root .h3cp-render-btn,
.h3cp-render-btn { width: 100%; min-height: 36px; justify-content: center; font-weight: 600; }
.h3cx-studio .h3cp-root .h3cp-render-btn:disabled,
.h3cp-render-btn:disabled { opacity: .55; }
.h3cp-render-hint { color: #f0c674; }
.h3cp-mask-card { display: flex; flex-direction: column; gap: 8px; }
.h3cp-mask-head { display: flex; align-items: center; justify-content: space-between; gap: 6px; flex-wrap: wrap; }
.h3cp-boxes-actions { display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.h3cp-boxes-badge { padding: 1px 6px; border-radius: 9px; font-size: 11px; font-weight: 600; background: rgba(255,59,48,.16); color: #ffb3ae; border: 1px solid rgba(255,59,48,.42); font-variant-numeric: tabular-nums; }
.h3cp-boxes-badge[hidden] { display: none; }
.h3cp-boxes-chips { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; }
.h3cp-boxes-chips[hidden] { display: none; }
.h3cp-box-chip { display: inline-flex; align-items: center; gap: var(--h3c-target-gap, 4px); max-width: 100%; border-radius: 4px; border: 1px solid #444d5e; background: #161920; padding: 1px 4px 1px 6px; font-size: 11px; color: #dfe3ea; }
.h3cp-box-chip.is-change { border-color: rgba(255,59,48,.55); }
.h3cp-box-chip.is-keep { border-color: rgba(34,197,94,.55); }
.h3cp-box-chip-btn { display: inline-block; box-sizing: border-box; min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); line-height: 20px; background: transparent; border: 0; color: inherit; font: inherit; padding: 2px 0; cursor: pointer; text-align: left; max-width: 220px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.h3cp-box-remove { display: inline-flex; align-items: center; justify-content: center; min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); background: transparent; border: 0; color: #9aa4b4; cursor: pointer; padding: 0; font-size: 12px; line-height: 1; }
.h3cp-box-remove:hover:not(:disabled) { color: #ff8a80; }
.h3cp-lock-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.h3cp-lock-tip { margin: 0; padding: 6px 8px; border-radius: 5px; background: rgba(240,180,90,.12); border: 1px solid rgba(240,180,90,.38); color: #f6e3bf; font-size: 11px; line-height: 1.4; }
.h3cp-adv-mask-details { border-top: 1px solid #2c313c; padding-top: 6px; }
.h3cp-adv-mask-details > summary { cursor: pointer; font-size: 12px; font-weight: 500; color: #aab1bd; user-select: none; }
.h3cp-adv-mask-details > summary:hover { color: #dfe3ea; }
.h3cp-adv-mask-body { display: flex; flex-direction: column; gap: 8px; margin-top: 8px; }
.h3cp-mask-tools { display: inline-flex; align-items: center; gap: 3px; flex-wrap: wrap; }
.h3cp-mask-tools .h3ct-button[aria-pressed="true"] { background: #2a3a55; border-color: #5b84c9; color: #e3edff; }
.h3cp-mask-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; min-width: 0; }
.h3cp-mask-actions { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.h3cp-mask-kf { display: flex; flex-direction: column; gap: 6px; padding-top: 8px; border-top: 1px solid #2c313c; min-width: 0; }
.h3cp-mask-kf-head { display: flex; align-items: center; justify-content: space-between; gap: 6px; flex-wrap: wrap; }
.h3cp-mask-kf-title { margin: 0; font-size: 12px; font-weight: 600; color: #c9d1dd; }
.h3cp-mask-kf-editor { display: flex; flex-direction: column; gap: 6px; padding: 8px; border-radius: 5px;
  background: #161920; border: 1px solid #2c313c; min-width: 0; }
.h3cp-mask-kf-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 6px; min-width: 0; }
.h3cp-mask-kf-field { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.h3cp-mask-kf-field .h3cp-label { font-size: 11px; white-space: nowrap; }
.h3cx-inspector .h3cp-root input.h3cp-mask-kf-num,
.h3cp-root input.h3cp-mask-kf-num { width: 100%; min-width: 0; text-align: center; font-variant-numeric: tabular-nums; }
.h3cp-mask-kf-file-row { display: flex; align-items: center; justify-content: space-between; gap: 6px; flex-wrap: wrap; min-width: 0; }
.h3cp-mask-kf-file-badge { display: inline-flex; align-items: center; align-self: center; gap: 4px;
  padding: 2px 7px; border-radius: 4px; background: rgba(91,143,232,.16); border: 1px solid #4869a6;
  color: #cfe0ff; font-size: 11px; line-height: 1.35; overflow-wrap: anywhere; }
.h3cp-mask-kf-file-actions { display: inline-flex; align-items: center; gap: 4px; flex-wrap: wrap; }
.h3cp-mask-thumb { max-width: 120px; max-height: 68px; border-radius: 4px; border: 1px solid #3a414d; background: #0e1015; object-fit: contain; }
.h3cp-sr-only { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0, 0, 0, 0); clip-path: inset(50%); white-space: nowrap; border: 0; }
.h3cp-mask-inline-host { position: relative; width: 100%; background: #0e1015; border: 1px solid #3a414d; border-radius: 6px; overflow: hidden; }
.h3cp-mask-overlay { position: absolute; inset: 0; z-index: 8; display: flex; flex-direction: column; align-items: center; justify-content: center; background: rgba(12, 14, 18, 0.24); }
.h3cp-mask-overlay-bar { position: absolute; top: 8px; left: 8px; right: 8px; z-index: 2; display: flex; flex-direction: column; gap: 5px; padding: 6px 8px; border-radius: 6px; background: rgba(20, 23, 30, 0.94); border: 1px solid #444d5e; font-size: 11px; color: #dfe3ea; max-height: calc(100% - 16px); overflow-y: auto; }
.h3cp-mask-bar-row { display: flex; align-items: center; gap: 5px; flex-wrap: wrap; min-width: 0; }
.h3cp-mask-bar-primary { justify-content: space-between; }
.h3cp-mask-bar-group { display: inline-flex; align-items: center; gap: 5px; flex-wrap: wrap; min-width: 0; }
.h3cp-mask-bar-end { margin-left: auto; display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.h3cp-mask-bar-sep { width: 1px; height: 16px; background: #444d5e; margin: 0 2px; flex: 0 0 1px; }
.h3cp-mask-unsaved { font-size: 11px; font-weight: 500; color: #f6e3bf; white-space: nowrap; }
.h3cp-mask-unsaved[hidden] { display: none; }
.h3cp-mask-confirm { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; margin-top: 2px; padding: 6px 8px; border-radius: 6px; background: #261d12; border: 1px solid #d9a04a; color: #f6e3bf; }
.h3cp-mask-confirm[hidden] { display: none; }
.h3cp-mask-confirm-text { font-size: 12px; font-weight: 500; color: #f6e3bf; }
.h3cp-mask-confirm-actions { display: inline-flex; align-items: center; gap: 5px; flex-wrap: wrap; margin-left: auto; }
.h3cx-studio .h3cp-mask-overlay-bar .h3cp-mask-discard-btn,
.h3cp-mask-overlay-bar .h3cp-mask-discard-btn { border-color: #d9534f88; color: #ffb4ab; }
.h3cx-studio .h3cp-mask-overlay-bar .h3cp-mask-discard-btn:hover:not(:disabled),
.h3cp-mask-overlay-bar .h3cp-mask-discard-btn:hover:not(:disabled) { background: rgba(217, 83, 79, 0.18); border-color: #ff8a80; color: #ffd4d0; }
.h3cp-mask-overlay-bar .h3ct-button[aria-pressed="true"] { background: #2a3a55; border-color: #5b84c9; color: #e3edff; }
.h3cp-mask-rect-controls { display: inline-flex; align-items: center; gap: 5px; flex-wrap: wrap; }
.h3cp-mask-rect-field { display: inline-flex; align-items: center; gap: 3px; font-size: 11px; color: #c3cad4; white-space: nowrap; }
.h3cx-studio .h3cp-mask-overlay-bar input.h3cp-mask-rect-num,
.h3cp-mask-overlay-bar input.h3cp-mask-rect-num { width: 46px; min-width: 46px; padding: 2px 4px; min-height: 24px; font-size: 11px; text-align: center; font-variant-numeric: tabular-nums; }
.h3cp-mask-presets { display: inline-flex; align-items: center; gap: 4px; flex-wrap: wrap; }
.h3cp-mask-canvas-wrap { position: relative; width: 100%; height: 100%; display: flex; align-items: center; justify-content: center; }
.h3cp-mask-canvas { width: 100%; height: 100%; object-fit: contain; cursor: crosshair; touch-action: none; opacity: 0.62; mix-blend-mode: screen; display: block; }
.h3cp-mask-canvas:focus-visible { outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color, #8fbcff); outline-offset: var(--h3c-focus-offset-inset, -2px); }
.h3cp-mask-reticle { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; pointer-events: none; z-index: 1; display: block; }
.h3cp-mask-inline-host .h3cp-mask-overlay { position: relative; inset: auto; align-items: stretch; justify-content: flex-start; }
.h3cp-mask-inline-host .h3cp-mask-overlay-bar { position: static; margin: 6px; max-height: none; }
.h3cp-mask-inline-host .h3cp-mask-canvas-wrap { width: 100%; height: auto; aspect-ratio: 16 / 9; }
`;

export const CHUNK_MEDIA_MODES = [
  ['auto', 'Auto'],
  ['video_audio', 'Video+Audio'],
  ['video', 'Video'],
  ['keyframes', 'Keyframes'],
];

const MEDIA_MODE_LABELS = {
  auto: 'Auto',
  video_audio: 'Video+Audio',
  video: 'Video',
  keyframes: 'Keyframes',
  none: 'Text only',
};

const EXIT_MODE_HINTS = {
  keep_ending: 'Returns to the original clip after this patch ends.',
  continue_to_end: 'Re-generates from this patch through the end of the clip.',
};

const TABS = [
  ['edit', 'write', 'Edit'],
  ['settings', 'settings', 'Settings'],
  ['takes', 'takes', 'Takes'],
];

let nextInspectorId = 1;

export function formatMediaRouteCaption(route, selectedMode = 'auto') {
  if (route && typeof route === 'object' && route.mode) {
    const label = MEDIA_MODE_LABELS[route.mode] ?? route.mode;
    const detail = route.reason || route.clip_name || '';
    return detail ? `Using ${label} (${detail})` : `Using ${label}`;
  }
  const mode = String(selectedMode || 'auto').toLowerCase();
  const fallbacks = {
    auto: 'Auto picks video, audio, or keyframes for your AI model',
    video_audio: 'Sends chunk video and audio track',
    video: 'Sends chunk video frames',
    keyframes: 'Sends extracted PNG keyframes',
  };
  return fallbacks[mode] ?? `Vision input: ${mode}`;
}

export function computeContainRect(containerRect, contentWidth, contentHeight) {
  const left = Number(containerRect?.left) || 0;
  const top = Number(containerRect?.top) || 0;
  const bw = Number(containerRect?.width) || 0;
  const bh = Number(containerRect?.height) || 0;
  const cw = Number(contentWidth) || 0;
  const ch = Number(contentHeight) || 0;
  if (!(bw > 0) || !(bh > 0)) {
    return {left, top, width: Math.max(0, bw), height: Math.max(0, bh)};
  }
  if (!(cw > 0) || !(ch > 0)) {
    return {left, top, width: bw, height: bh};
  }
  const scale = Math.min(bw / cw, bh / ch);
  const rw = cw * scale;
  const rh = ch * scale;
  return {
    left: left + (bw - rw) / 2,
    top: top + (bh - rh) / 2,
    width: rw,
    height: rh,
  };
}

export function drawMaskWithAffineTransform(ctx2d, image, width, height, transform = null, {invert = false} = {}) {
  if (!ctx2d || !image || !(width > 0) || !(height > 0)) return;
  const tx = Number.isFinite(Number(transform?.tx)) ? Number(transform.tx) : 0;
  const ty = Number.isFinite(Number(transform?.ty)) ? Number(transform.ty) : 0;
  const sx = Number.isFinite(Number(transform?.sx)) && Number(transform.sx) > 0 ? Number(transform.sx) : 1;
  const sy = Number.isFinite(Number(transform?.sy)) && Number(transform.sy) > 0 ? Number(transform.sy) : 1;
  const rotDeg = Number.isFinite(Number(transform?.rot_deg)) ? Number(transform.rot_deg) : 0;
  const isIdentity = tx === 0 && ty === 0 && sx === 1 && sy === 1 && rotDeg === 0;
  if (isIdentity) {
    ctx2d.drawImage?.(image, 0, 0, width, height);
  } else {
    const cx = width / 2;
    const cy = height / 2;
    ctx2d.save?.();
    ctx2d.translate?.(cx + tx, cy + ty);
    if (rotDeg !== 0) ctx2d.rotate?.((rotDeg * Math.PI) / 180);
    if (sx !== 1 || sy !== 1) ctx2d.scale?.(sx, sy);
    ctx2d.translate?.(-cx, -cy);
    ctx2d.drawImage?.(image, 0, 0, width, height);
    ctx2d.restore?.();
  }
  if (invert) {
    ctx2d.save?.();
    ctx2d.globalCompositeOperation = 'difference';
    ctx2d.fillStyle = '#ffffff';
    ctx2d.fillRect?.(0, 0, width, height);
    ctx2d.restore?.();
  }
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
  if (title) node.title = title;
  node.addEventListener('click', (event) => {
    event.preventDefault();
    onClick(event);
  });
  return node;
}

function option(value, text) {
  const node = el('option', null, text);
  node.value = value;
  return node;
}

function injectStyle() {
  ensureFocusStyle();
  ensureThemeStyle();
  if (typeof document === 'undefined' || document.getElementById(STYLE_ID)) return;
  const style = el('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

const formatTakeStamp = (created) => (typeof created === 'string' && created.length >= 16
  ? `${created.slice(5, 10)} ${created.slice(11, 16)}` : String(created || 'saved take'));

function defaultViewUrl(file) {
  if (!file?.filename) return '';
  const params = new URLSearchParams({
    filename: file.filename,
    subfolder: file.subfolder ?? '',
    type: file.type ?? 'output',
  });
  return `/view?${params.toString()}`;
}

function guideFrameOf(patch) {
  if (!patch) return 0;
  const min = Number.isInteger(patch.in_frame) ? patch.in_frame : 0;
  const max = Number.isInteger(patch.out_frame) ? Math.max(min, patch.out_frame - 1) : min;
  if (Array.isArray(patch.keyframe_guides) && patch.keyframe_guides.length) {
    const first = patch.keyframe_guides[0]?.frame;
    if (Number.isInteger(first)) return Math.max(min, Math.min(max, first));
  }
  const raw = Number.isInteger(patch.guide_frame) ? patch.guide_frame : min;
  return Math.max(min, Math.min(max, raw));
}

function guidesOf(patch) {
  if (!patch) return [];
  if (Array.isArray(patch.keyframe_guides)) {
    return patch.keyframe_guides
      .filter((g) => g && typeof g === 'object' && Number.isInteger(g.frame))
      .map((g) => ({
        frame: g.frame,
        image: g.image ?? null,
        retouch_prompt: typeof g.retouch_prompt === 'string' ? g.retouch_prompt : '',
      }));
  }
  return [{
    frame: guideFrameOf(patch),
    image: patch.keyframe_image ?? null,
    retouch_prompt: typeof patch.retouch_prompt === 'string' ? patch.retouch_prompt : '',
  }];
}

function nextAvailableGuideFrame(patch, preferredFrame = null) {
  if (!patch) return null;
  const lo = Number.isInteger(patch.in_frame) ? patch.in_frame : 0;
  const hi = Number.isInteger(patch.out_frame) ? patch.out_frame - 1 : lo;
  if (hi < lo) return null;
  const used = new Set(guidesOf(patch).map((g) => g.frame));
  if (Number.isFinite(preferredFrame)) {
    const clamped = Math.max(lo, Math.min(hi, Math.round(preferredFrame)));
    if (!used.has(clamped)) return clamped;
  }
  const mid = Math.floor((lo + hi) / 2);
  if (!used.has(mid)) return mid;
  for (let f = lo; f <= hi; f += 1) {
    if (!used.has(f)) return f;
  }
  return null;
}

function maskKeyframesOf(patch) {
  const raw = patch?.spatial_mask?.keyframes;
  if (!Array.isArray(raw) || !raw.length) return [];
  return raw
    .filter((kf) => kf && typeof kf === 'object' && Number.isFinite(Number(kf.frame)))
    .map((kf) => ({
      frame: Math.round(Number(kf.frame)),
      tx: Number.isFinite(Number(kf.tx)) ? Number(kf.tx) : 0,
      ty: Number.isFinite(Number(kf.ty)) ? Number(kf.ty) : 0,
      sx: Number.isFinite(Number(kf.sx)) && Number(kf.sx) > 0 ? Number(kf.sx) : 1,
      sy: Number.isFinite(Number(kf.sy)) && Number(kf.sy) > 0 ? Number(kf.sy) : 1,
      rot_deg: Number.isFinite(Number(kf.rot_deg)) ? Number(kf.rot_deg) : 0,
      ...(kf.file && typeof kf.file === 'object' ? {file: structuredClone(kf.file)} : {}),
    }))
    .sort((a, b) => a.frame - b.frame);
}

function nextAvailableMaskKeyframeFrame(patch, preferredFrame = null) {
  if (!patch) return null;
  const lo = Number.isInteger(patch.in_frame) ? patch.in_frame : 0;
  const hi = Number.isInteger(patch.out_frame) ? patch.out_frame - 1 : lo;
  if (hi < lo) return null;
  const used = new Set(maskKeyframesOf(patch).map((kf) => kf.frame));
  if (Number.isFinite(preferredFrame)) {
    const clamped = Math.max(lo, Math.min(hi, Math.round(preferredFrame)));
    if (!used.has(clamped)) return clamped;
  }
  if (!used.has(lo)) return lo;
  if (!used.has(hi)) return hi;
  const mid = Math.floor((lo + hi) / 2);
  if (!used.has(mid)) return mid;
  for (let f = lo; f <= hi; f += 1) {
    if (!used.has(f)) return f;
  }
  return null;
}

function clipLocalPlayhead(inspector, editor, boxIndex) {
  const box = editor?.state?.boxes?.[boxIndex];
  if (!box) return null;
  const studio = inspector?.studio;
  const globalFrame = studio?.currentPlayheadFrame?.() ?? editor.playheadFrame;
  if (!Number.isFinite(globalFrame)) return null;
  const video = studio?.activeVideo?.();
  const isChosenNonClip = video?.dataset?.view === 'chosen' && (studio?.chosen?.bridge || studio?.chosen?.patch);
  if (video && video.dataset?.box === box.id
    && ['take', 'chosen'].includes(video.dataset?.view)
    && !isChosenNonClip
    && video.dataset?.stacked !== '1') {
    const videoTimelineFrame = studio?.timelineFrameOf?.(video);
    if (Number.isFinite(videoTimelineFrame) && Math.round(videoTimelineFrame) === Math.round(globalFrame)) {
      if (typeof studio?.clipLocalFrameFor === 'function') {
        return studio.clipLocalFrameFor(box.id);
      }
      return Math.max(0, Math.round((Number(video.currentTime) || 0) * model.FPS));
    }
  }
  const clipStart = tracks.startFrame(editor.state, box.id, (item, i) => model.visibleFrames(editor.state, i));
  return model.timelineOffsetToSourceFrame(editor.state, boxIndex, globalFrame - clipStart, { inclusive: true });
}

function computeSnappedWindow(editor, boxIndex, patch, exitModeOverride = null) {
  if (!editor?.state?.boxes?.[boxIndex] || !patch) return null;
  const kind = patch.kind ?? 'ai_chunk';
  if (kind !== 'ai_chunk' && kind !== 'keyframe_chunk') return null;
  const rendered = model.renderedFrames(editor.state, boxIndex);
  if (!(rendered > 0)) return null;
  const context = model.isFresh(editor.state, boxIndex) ? 0 : (editor.host?.context?.() ?? 39);
  const carryBudget = Math.max(model.GRID_BASE, editor.host?.context?.() ?? 39);
  const exitMode = exitModeOverride ?? patch.exit_mode ?? 'keep_ending';
  try {
    return model.computeSnappedPatchWindow(
      rendered,
      context,
      patch.in_frame,
      patch.out_frame,
      exitMode,
      carryBudget,
      model.maxFrames(editor.state),
    );
  } catch {
    return patch.snapped_start != null && patch.snapped_end != null
      ? {snapped_start: patch.snapped_start, snapped_end: patch.snapped_end}
      : null;
  }
}

const DEFAULT_AUDIO_MODES = [
  ['keep_original', {
    id: 'keep_original',
    label: 'Keep original audio',
    kinds: ['ai_chunk', 'keyframe_chunk', 'take'],
    usesGpu: true,
    suppressStale: false,
    hint: 'Keep the clip’s original soundtrack and only replace visuals.',
  }],
  ['regenerate', {
    id: 'regenerate',
    label: 'Regenerate video + audio',
    kinds: ['ai_chunk', 'keyframe_chunk', 'take'],
    usesGpu: true,
    suppressStale: false,
    hint: 'Generate new video and audio inside this patch (20 ms crossfade at edges).',
  }],
];

const DEFAULT_KIND_SECTIONS = [
  ['ai_chunk', {
    kind: 'ai_chunk',
    label: 'Visual AI',
    icon: 'sparkles',
    showPrompt: true,
    showExitMode: true,
    showLoosenRef: true,
    showRenderControls: true,
    showPatchTakes: true,
    showStaleBanner: true,
  }],
  ['take', {
    kind: 'take',
    label: 'Promoted Take',
    showPrompt: false,
    showExitMode: false,
    showLoosenRef: false,
    showRenderControls: false,
    showPatchTakes: false,
    showStaleBanner: false,
    render(container, {patch}) {
      const card = el('div', 'h3cp-card');
      card.append(
        el('p', 'h3cp-group-title', 'Comp lane from saved take'),
        el('p', 'h3cp-note',
          `Overlays saved take (${formatTakeStamp(patch.source_take)}) over ${model.seconds(patch.in_frame)}s–${model.seconds(patch.out_frame)}s (f${patch.in_frame}–f${patch.out_frame}) with zero GPU render.`),
      );
      container.append(card);
    },
  }],
];

export class PatchInspector {
  static audioModeOptions = new Map(DEFAULT_AUDIO_MODES);
  static kindControls = new Map(DEFAULT_KIND_SECTIONS);

  static registerAudioMode(id, spec) {
    if (!id || typeof id !== 'string') throw new Error('registerAudioMode requires a string id.');
    PatchInspector.audioModeOptions.set(id, {id, usesGpu: true, ...(spec ?? {})});
  }

  static registerKindSection(kind, spec) {
    if (!kind || typeof kind !== 'string') throw new Error('registerKindSection requires a string kind.');
    PatchInspector.kindControls.set(kind, {kind, ...(spec ?? {})});
  }

  // Accepts a Studio instance (owner.host?.editor), a TimelineEditor instance directly, or `{ editor, studio }`.
  constructor(owner) {
    injectStyle();
    if (owner && typeof owner === 'object' && ('editor' in owner || 'studio' in owner) && !owner.state && !owner.pages) {
      this._studio = owner.studio ?? null;
      this._editor = owner.editor ?? null;
    } else if (owner?.state && typeof owner.commit === 'function') {
      this._editor = owner;
      this._studio = null;
    } else {
      this._studio = owner ?? null;
      this._editor = null;
    }

    this.instanceId = nextInspectorId++;
    this.audioModeOptions = new Map();
    this.kindControls = new Map();
    this.target = null; // { boxId, patchId }
    this.activeTab = 'edit';
    this.aiBusy = false;
    this._aiTicket = 0;
    this._kfBusy = false;
    this._kfTicket = 0;
    this._kfNotes = new Map();
    this._kfDismissedReceipts = new Map();
    this._selectedGuideFrames = new Map();
    this._maskBusy = false;
    this._maskTicket = 0;
    this._maskLoadTicket = 0;
    this._maskTargetKey = null;
    this._maskOpen = false;
    this._boxesOverlayOpen = false;
    this._boxFeatherPx = 16;
    this._boxMaskDirtyKeys = new Set();
    this._boxMaskCompileTicket = 0;
    this._advMaskAutoKey = null;
    this._maskTool = 'brush'; // 'brush' | 'eraser' | 'rect'
    this._maskBrushSize = 28;
    this._maskFeatherPx = 12;
    this._maskDilationPx = 0;
    this._maskInvert = false;
    this._selectedMaskKeyframeFrames = new Map();
    this._maskKfListKey = null;
    this._renderedMaskKfKey = null;
    this._maskDirty = false;
    this._maskDrawing = false;
    this._maskDragStart = null;
    this._maskDragCurrent = null;
    this._maskStrokes = [];
    this._maskRedoStrokes = [];
    this._maskSavedDepth = 0;
    this._maskBaseImage = null;
    this._maskBaseFileKey = null;
    this._maskBaseBbox = null;
    this._maskBaseTransform = null;
    this._maskSaveTargetFrame = null;
    this._maskSaveOverlayBtn = null;
    this._maskUndoBtn = null;
    this._maskRedoBtn = null;
    this._maskOverlayClearBtn = null;
    this._maskUnsavedEl = null;
    this._maskConfirmEl = null;
    this._maskConfirmTextEl = null;
    this._maskConfirmSaveBtn = null;
    this._maskConfirmDiscardBtn = null;
    this._maskConfirmKeepBtn = null;
    this._maskPendingExit = null;
    this._maskConfirmReturnFocus = null;
    this._maskVideoMetaTarget = null;
    this._onMaskVideoMeta = null;
    this._maskNotes = new Map();
    this._maskOverlayEl = null;
    this._maskCanvasWrapEl = null;
    this._maskCanvasEl = null;
    this._maskReticleCanvasEl = null;
    this._maskResizeObserver = null;
    this._maskObservedStageEl = null;
    this._maskObservedRefEl = null;
    this._onMaskWindowResize = null;
    this._maskLiveEl = null;
    this._maskDescEl = null;
    this._maskRectInputs = null;
    this._maskCursor = null;
    this._maskCanvasFocused = false;
    this._maskKeyStrokeActive = false;
    this._maskEscapeHandled = new WeakSet();
    this._maskShortcutHandled = new WeakSet();
    this._maskEscapeBound = false;
    this._onMaskKeyDown = (event) => this._handleMaskKeyDown(event);
    this._maskOverlayToolButtons = new Map();
    this._maskFocusManager = createModalFocusManager({
      container: () => this._maskOverlayEl,
      initialFocus: () => this._maskOverlayToolButtons.get(this._maskTool) ?? this._maskCanvasEl ?? this._maskOverlayEl,
      fallbackFocus: () => this.maskToggleBtn,
      setAriaModal: false,
    });
    this._stillGeneratorState = null;
    this._stillProbeTicket = 0;
    this._stillProbeKey = null;
    this._modeSwitcherKey = null;
    this._modeSwitcherButtons = new Map();
    this._kindSectionSpec = null;
    this._kindSectionKey = null;
    this._audioExtraSpec = null;
    this._audioExtraKey = null;
    this._bypassIconState = null;
    this.mediaMode = 'auto';
    this._defaultMediaMode = 'auto';
    this._mediaModeUserSet = false;
    this.defaultMediaRoute = null;
    this.lastMediaRoute = null;
    this._patchMediaRoutes = new Map();
    this.note = null;
    this.takesPanel = null;
    this._takesPanelEditor = null;

    this.root = el('div', 'h3cp-root');
    this.root.setAttribute('aria-label', 'Chunk patch inspector');
    this.emptyEl = el('p', 'h3cx-note', 'Patch no longer exists.');
    this.emptyEl.hidden = true;

    this.contentEl = el('div', 'h3cp-root');
    this._buildDom();
    this.root.append(this.emptyEl, this.contentEl);
  }

  get editor() {
    return this._editor ?? this._studio?.host?.editor ?? null;
  }

  get studio() {
    return this._studio ?? null;
  }

  registerAudioMode(id, spec) {
    if (!id || typeof id !== 'string') throw new Error('registerAudioMode requires a string id.');
    this.audioModeOptions.set(id, {id, usesGpu: true, ...(spec ?? {})});
    if (this.target) this.render();
  }

  registerKindSection(kind, spec) {
    if (!kind || typeof kind !== 'string') throw new Error('registerKindSection requires a string kind.');
    this.kindControls.set(kind, {kind, ...(spec ?? {})});
    if (this.target) this.render();
  }

  getAudioModeSpec(id) {
    return this.audioModeOptions.get(id) ?? PatchInspector.audioModeOptions.get(id) ?? null;
  }

  getKindSpec(kind) {
    return this.kindControls.get(kind) ?? PatchInspector.kindControls.get(kind) ?? null;
  }

  audioModesForKind(kind) {
    const merged = new Map(PatchInspector.audioModeOptions);
    for (const [id, spec] of this.audioModeOptions) merged.set(id, spec);
    return [...merged.values()].filter((spec) => !spec.kinds || spec.kinds.includes(kind));
  }

  editableKinds() {
    const merged = new Map(PatchInspector.kindControls);
    for (const [kind, spec] of this.kindControls) merged.set(kind, spec);
    return [...merged.values()].filter((spec) => spec.kind !== 'take');
  }

  syncDefaultMediaMode(mode, route = null) {
    if (CHUNK_MEDIA_MODES.some(([id]) => id === mode)) {
      this._defaultMediaMode = mode;
      if (!this._mediaModeUserSet) {
        this.mediaMode = mode;
        if (this.mediaModeSelect) this.mediaModeSelect.value = mode;
      }
    }
    this.defaultMediaRoute = route ?? null;
    if (this.mediaRouteEl) setText(this.mediaRouteEl, formatMediaRouteCaption(this._effectiveMediaRoute(), this.mediaMode));
  }

  _effectiveMediaRoute() {
    if (this.lastMediaRoute) return this.lastMediaRoute;
    if (!this._mediaModeUserSet || this.mediaMode === this._defaultMediaMode) return this.defaultMediaRoute;
    return null;
  }

  _targetKey() {
    return this.target ? `${this.target.boxId}:${this.target.patchId}` : null;
  }

  setTab(key, {syncHint = true} = {}) {
    const next = this.tabButtons[key] && !this.tabButtons[key].hidden ? key : 'edit';
    this.activeTab = next;
    for (const [id] of TABS) {
      const btn = this.tabButtons[id];
      const panel = this.tabPanels[id];
      const selected = id === next;
      btn.setAttribute('aria-selected', String(selected));
      btn.tabIndex = selected ? 0 : -1;
      panel.hidden = !selected;
    }
    if (syncHint) this._syncRenderBlockedUi();
  }

  show(boxId, patchId, {force = false} = {}) {
    const prevKey = this._targetKey();
    const nextKey = boxId && patchId ? `${boxId}:${patchId}` : null;
    if (prevKey !== nextKey && !force && this._maskOpen && this._maskDirty) {
      this._requestMaskExit({type: 'switch', boxId, patchId, restoreFocus: false});
      return false;
    }
    this.target = nextKey ? {boxId, patchId} : null;
    if (prevKey !== nextKey || (!nextKey && force && (this._maskOpen || this._maskDirty || this._maskStrokes.length || this._maskRedoStrokes.length))) {
      this.closeVisualBoxesOverlay();
      this.closeMaskEditor({restoreFocus: false, force: true, discardDirty: true});
      this._resetMaskCanvasState({resetParams: true});
      this._boxFeatherPx = 16;
      this._advMaskAutoKey = null;
      this._maskTargetKey = nextKey;
      this.note = null;
      this.activeTab = 'edit';
      if (this.refsDetailsEl) this.refsDetailsEl.open = false;
      if (this.aiNoteEl) {
        setText(this.aiNoteEl, '');
        this.aiNoteEl.classList.remove('problem');
        this.aiNoteEl.hidden = true;
      }
      this.lastMediaRoute = nextKey ? (this._patchMediaRoutes.get(nextKey) ?? null) : null;
      this._stillProbeKey = null;
    }
    this.render();
    return true;
  }

  invalidateStillProbe({rerender = true} = {}) {
    this._stillProbeKey = null;
    this._stillGeneratorState = null;
    this._stillProbeTicket += 1;
    if (rerender && this.target) this.render();
  }

  inspect(boxId, patchId) {
    return this.show(boxId, patchId);
  }

  open(target) {
    return this.show(target?.boxId, target?.patchId);
  }

  _resolveTarget(boxId, patchId) {
    const editor = this.editor;
    if (!editor || !boxId || !patchId) return null;
    const boxIndex = editor.state.boxes.findIndex((b) => b.id === boxId);
    if (boxIndex < 0) return null;
    const box = editor.state.boxes[boxIndex];
    const patch = (box.patches ?? []).find((p) => p.id === patchId) ?? null;
    if (!patch) return null;
    const patchStatus = editor.patchStatusOf?.(box, patch.id) ?? null;
    const isStale = Boolean(editor.isPatchStale?.(box, patch));
    const trackLocked = tracks.isBoxOnLockedTrack(editor.state, box);
    const lockMessage = trackLocked ? tracks.trackLockedMessage(editor.state, box.track) : '';
    const readOnly = (editor.readOnly?.length ?? 0) > 0 || trackLocked;
    return {editor, box, boxIndex, patch, patchStatus, isStale, readOnly, trackLocked, lockMessage};
  }

  _resolve() {
    if (!this.target) return null;
    return this._resolveTarget(this.target.boxId, this.target.patchId);
  }

  _updateSpecific(boxId, patchId, updates, options = {}) {
    const ctx = this._resolveTarget(boxId, patchId);
    if (!ctx || ctx.readOnly) return null;
    const isCurrent = this.target?.boxId === boxId && this.target?.patchId === patchId;
    try {
      const updated = ctx.editor.updatePatch
        ? ctx.editor.updatePatch(ctx.box.id, ctx.patch.id, updates, options)
        : (() => {
            if (!options.typing) ctx.editor.host?.undoStep?.();
            const res = model.updatePatch(ctx.editor.state, ctx.boxIndex, ctx.patch.id, updates, options);
            if (options.typing) ctx.editor.typed?.();
            else ctx.editor.commit();
            if (!options.typing) ctx.editor.host?.undoStep?.();
            return res;
          })();
      if (isCurrent) {
        this.note = null;
        if (!options.typing) this.render();
      }
      if (updates && 'spatial_mask' in updates) {
        this.studio?.syncStageMaskPreview?.();
      }
      return updated;
    } catch (error) {
      if (isCurrent) {
        this.note = {text: formatUserError(error), problem: true};
        this.render();
      }
      return null;
    }
  }

  _update(updates, options = {}) {
    if (!this.target) return null;
    return this._updateSpecific(this.target.boxId, this.target.patchId, updates, options);
  }

  takeCount() {
    const count = Math.round(Number(this.takesSelect?.value));
    return Number.isFinite(count) ? Math.min(MAX_TAKES, Math.max(1, count)) : 1;
  }

  insertReference(text) {
    const ctx = this._resolve();
    if (!ctx || ctx.readOnly || this.promptWrapEl.hidden) return false;
    if (this.activeTab !== 'edit') this.setTab('edit');
    const area = this.promptEl;
    const current = area.value ?? '';
    const start = Number.isInteger(area.selectionStart) ? area.selectionStart : current.length;
    const end = Number.isInteger(area.selectionEnd) ? area.selectionEnd : current.length;
    const before = current.slice(0, start);
    const after = current.slice(end);
    const padLeft = before && !/\s$/.test(before) ? ' ' : '';
    const padRight = after && !/^\s/.test(after) ? ' ' : '';
    const next = `${before}${padLeft}${text}${padRight}${after}`;
    area.value = next;
    const pos = before.length + padLeft.length + text.length;
    if (typeof area.setSelectionRange === 'function') {
      try { area.setSelectionRange(pos, pos); } catch { /* synthetic */ }
    }
    this._update({prompt: next}, {typing: false});
    area.focus?.();
    return true;
  }

  _renderButtonLabel(patch, audioSpec, renderCtx) {
    const count = this.takeCount();
    const customLabel = typeof audioSpec?.renderButtonLabel === 'function'
      ? audioSpec.renderButtonLabel(patch, renderCtx)
      : audioSpec?.renderButtonLabel;
    if (customLabel) {
      if (count > 1 && customLabel === 'Render audio patch') return `Render ${count} audio takes`;
      return customLabel;
    }
    return count > 1 ? `Render ${count} takes` : 'Render patch';
  }

  _syncRenderButtonLabel() {
    const ctx = this._resolve();
    if (!ctx) return;
    const audioSpec = this.getAudioModeSpec(ctx.patch.audio_mode);
    const {blockedReason} = this._renderBlockedState(ctx);
    const label = this._renderButtonLabel(ctx.patch, audioSpec, {
      inspector: this,
      editor: ctx.editor,
      box: ctx.box,
      boxIndex: ctx.boxIndex,
      patch: ctx.patch,
      patchStatus: ctx.patchStatus,
      isStale: ctx.isStale,
      readOnly: ctx.readOnly,
      updatePatch: (updates, opts) => this._update(updates, opts),
      commit: () => ctx.editor.commit(),
      refresh: () => this.render(),
    });
    setIconLabel(this.renderBtn, label);
    this.renderBtn.title = blockedReason || 'Queue GPU render for this patch';
  }

  _renderBlockedState(ctx, renderCtx = null) {
    const {editor, box, boxIndex, patch, patchStatus, isStale, readOnly} = ctx;
    const kindSpec = this.getKindSpec(patch.kind) ?? this.getKindSpec('ai_chunk');
    const audioSpec = this.getAudioModeSpec(patch.audio_mode);
    const usesGpu = audioSpec ? audioSpec.usesGpu !== false : (patch.kind !== 'take');
    const evalFlag = (flag, fallback) => (typeof flag === 'function' ? Boolean(flag(patch, ctx)) : flag ?? fallback);
    const showPrompt = evalFlag(kindSpec?.showPrompt, patch.kind !== 'take') && usesGpu;
    const showRenderControls = evalFlag(kindSpec?.showRenderControls, patch.kind !== 'take') && usesGpu;
    if (!showRenderControls) {
      return {blockedReason: 'This patch does not require GPU rendering.', kindBlockedMsg: ''};
    }
    const effectiveCtx = renderCtx ?? {
      inspector: this,
      editor,
      box,
      boxIndex,
      patch,
      patchStatus,
      isStale,
      readOnly,
      updatePatch: (updates, opts) => this._update(updates, opts),
      commit: () => editor.commit(),
      refresh: () => this.render(),
    };
    const kindCheck = typeof kindSpec?.canRender === 'function'
      ? kindSpec.canRender(patch, effectiveCtx)
      : {ok: true};
    const emptyPrompt = showPrompt && !(patch.prompt ?? '').trim();
    const kindBlockedMsg = kindCheck && kindCheck.ok === false ? (kindCheck.reason || 'Patch is not ready to render') : '';
    const emptyPromptHint = this.activeTab === 'edit'
      ? 'Write what should change above (or ask AI Assist) to enable rendering'
      : 'Write what should change on the Edit tab (or ask AI Assist) to enable rendering';
    const blockedReason = readOnly ? (ctx.trackLocked ? ctx.lockMessage : 'Read-only timeline')
      : editor.queuing ? 'Render already queueing…'
      : editor.host?.hasVideo?.() === false ? 'Connect video output to render'
      : kindBlockedMsg ? kindBlockedMsg
      : emptyPrompt ? emptyPromptHint
      : '';
    return {blockedReason, kindBlockedMsg};
  }

  _syncRenderBlockedUi(ctx = null, renderCtx = null) {
    const live = ctx ?? this._resolve();
    if (!live) return '';
    const {blockedReason} = this._renderBlockedState(live, renderCtx);
    if (this.staleRerenderBtn) {
      this.staleRerenderBtn.disabled = Boolean(blockedReason);
      this.staleRerenderBtn.title = blockedReason || 'Queue a new render of this patch against the clip’s current base take';
    }
    if (this.renderBtn && !this.renderBtn.hidden) {
      this.renderBtn.disabled = Boolean(blockedReason);
      this.renderBtn.title = blockedReason || 'Queue GPU render for this patch';
      setText(this.renderHintEl, blockedReason);
      this.renderHintEl.hidden = !blockedReason;
    } else if (this.renderHintEl) {
      this.renderHintEl.hidden = true;
    }
    if (this.footerEl) {
      this.footerEl.hidden = this.renderBtn.hidden && this.renderHintEl.hidden && this.noteEl.hidden;
    }
    return blockedReason;
  }

  async renderChunk() {
    const ctx = this._resolve();
    if (!ctx || ctx.readOnly) return null;
    if (ctx.editor.typingTimer != null) ctx.editor.commit(false);
    let freshCtx = this._resolve();
    if (!freshCtx || freshCtx.readOnly) return null;
    const {blockedReason} = this._renderBlockedState(freshCtx);
    if (blockedReason) {
      this.note = {text: blockedReason, problem: true};
      this.render();
      return null;
    }
    const reqKey = `${freshCtx.box.id}:${freshCtx.patch.id}`;
    const hasChangeBoxes = Array.isArray(freshCtx.patch.visual_boxes)
      && freshCtx.patch.visual_boxes.some((b) => b?.intent === 'change');
    if (freshCtx.patch.lock_to_boxes && hasChangeBoxes
      && (this._boxMaskDirtyKeys.has(reqKey) || !freshCtx.patch.spatial_mask)) {
      const compiled = await this.compileMaskFromBoxes(freshCtx.box.id, freshCtx.patch.id);
      if (!compiled) return null;
      freshCtx = this._resolve();
      if (!freshCtx || freshCtx.readOnly) return null;
    }
    return freshCtx.editor.queueBatchTarget({
      count: this.takeCount(),
      boxIndex: freshCtx.boxIndex,
      layerId: null,
      patchId: freshCtx.patch.id,
      rebuild: false,
    });
  }

  async askAi() {
    const ctx = this._resolve();
    if (!ctx || ctx.readOnly || this.aiBusy) return null;
    const {editor, box, patch} = ctx;
    const reqBoxId = box.id;
    const reqPatchId = patch.id;
    const reqKey = `${reqBoxId}:${reqPatchId}`;
    const isAudioOnly = patch.kind === 'audio_patch';
    const visualBoxes = !isAudioOnly && Array.isArray(patch.visual_boxes) && patch.visual_boxes.length
      ? structuredClone(patch.visual_boxes)
      : null;
    const hasBoxNote = Boolean(visualBoxes?.some((b) => String(b?.note ?? '').trim()));
    const instruction = String(this.aiInput.value ?? '').trim();
    if (!instruction && !hasBoxNote) {
      setText(this.aiNoteEl, 'Type what you want to change first.');
      this.aiNoteEl.classList.add('problem');
      this.aiNoteEl.hidden = false;
      return null;
    }
    const callChunkEdit = typeof editor.host?.chunkEdit === 'function'
      ? (payload) => editor.host.chunkEdit(payload)
      : typeof editor.host?.storyClient?.chunkEdit === 'function'
        ? (payload) => editor.host.storyClient.chunkEdit(payload)
        : null;
    if (!callChunkEdit) {
      setText(this.aiNoteEl, 'AI Assist is unavailable (no Story client connected).');
      this.aiNoteEl.classList.add('problem');
      this.aiNoteEl.hidden = false;
      return null;
    }

    const ticket = ++this._aiTicket;
    this.aiBusy = true;
    this.aiAskBtn.disabled = true;
    setText(this.aiNoteEl, 'Drafting chunk edit…');
    this.aiNoteEl.classList.remove('problem');
    this.aiNoteEl.hidden = false;
    try {
      const timeline = parseJSON(model.serialize(editor.state));
      const priorHistory = Array.isArray(patch.ai_history) ? structuredClone(patch.ai_history) : [];
      const res = await callChunkEdit({
        timeline,
        sequence: editor.host.sequenceName?.() ?? '',
        box_id: reqBoxId,
        patch_id: reqPatchId,
        patch_kind: patch.kind,
        instruction,
        history: priorHistory,
        in_frame: patch.in_frame,
        out_frame: patch.out_frame,
        exit_mode: isAudioOnly ? 'keep_ending' : (patch.exit_mode ?? 'keep_ending'),
        audio_mode: isAudioOnly ? 'regenerate' : (patch.audio_mode ?? 'keep_original'),
        loosen_ref: isAudioOnly ? true : (patch.ref_mode ?? 'video_ref') === 'no_video_ref',
        current_prompt: patch.prompt ?? '',
        context_frames: editor.host.context?.() ?? 39,
        chunk_media_mode: this.mediaMode,
        ...(visualBoxes ? {visual_boxes: visualBoxes} : {}),
      });
      if (!res || res.ok === false) {
        throw new Error(res?.error || 'AI Assist failed.');
      }
      const live = this._resolveTarget(reqBoxId, reqPatchId);
      if (!live) return res;
      const stillSameTarget = this._targetKey() === reqKey;
      const liveIsAudioOnly = live.patch.kind === 'audio_patch';
      const nextExit = model.EXIT_MODES.includes(res.exit_mode) ? res.exit_mode : (live.patch.exit_mode ?? 'keep_ending');
      const nextAudio = liveIsAudioOnly
        ? (live.patch.audio_mode ?? 'ai_audio_only')
        : (model.VISUAL_AUDIO_MODES.includes(res.audio_mode)
          ? res.audio_mode : (live.patch.audio_mode ?? 'keep_original'));
      const nextRefMode = res.loosen_ref === true ? 'no_video_ref' : 'video_ref';
      const nextPrompt = typeof res.prompt === 'string' ? res.prompt : (live.patch.prompt ?? '');
      const snapped = liveIsAudioOnly ? null : computeSnappedWindow(live.editor, live.boxIndex, live.patch, nextExit);
      const baseHistory = Array.isArray(live.patch.ai_history) ? structuredClone(live.patch.ai_history) : priorHistory;
      const userTurnText = instruction
        || (visualBoxes?.filter((b) => String(b?.note ?? '').trim()).map((b) => `#${b.id}: ${b.note}`).join('; ') ?? '');
      const nextHistory = [
        ...baseHistory,
        {role: 'user', content: userTurnText},
        {
          role: 'assistant',
          content: res.note || nextPrompt,
          prompt: nextPrompt,
          ...(liveIsAudioOnly ? {audio_mode: nextAudio} : {
            exit_mode: nextExit,
            audio_mode: nextAudio,
            loosen_ref: Boolean(res.loosen_ref),
          }),
        },
      ];
      if (res.media_route) {
        this._patchMediaRoutes.set(reqKey, res.media_route);
        if (stillSameTarget) this.lastMediaRoute = res.media_route;
      }
      if (stillSameTarget) {
        this.aiInput.value = '';
        this.promptEl.value = nextPrompt;
      }
      // Populate prompt + toggles on the originating patch ONLY; NEVER auto-queue GPU renders.
      const patchUpdates = liveIsAudioOnly
        ? {prompt: nextPrompt, ai_history: nextHistory}
        : {
            prompt: nextPrompt,
            exit_mode: nextExit,
            audio_mode: nextAudio,
            ref_mode: nextRefMode,
            ai_history: nextHistory,
            ...(snapped ? {snapped_start: snapped.snapped_start, snapped_end: snapped.snapped_end} : {}),
          };
      this._updateSpecific(reqBoxId, reqPatchId, patchUpdates);
      if (this._targetKey() === reqKey) {
        const defaultDraftMsg = liveIsAudioOnly
          ? 'Draft updated — review and click Render audio patch when ready.'
          : 'Draft updated — review and click Render patch when ready.';
        setText(this.aiNoteEl, res.note || defaultDraftMsg);
        this.aiNoteEl.classList.remove('problem');
        this.aiNoteEl.hidden = false;
      }
      return res;
    } catch (error) {
      if (this._targetKey() === reqKey) {
        setText(this.aiNoteEl, formatUserError(error, 'Could not draft the chunk edit. Try again.'));
        this.aiNoteEl.classList.add('problem');
        this.aiNoteEl.hidden = false;
      }
      return null;
    } finally {
      if (ticket === this._aiTicket) this.aiBusy = false;
      this.render();
    }
  }

  _stillGeneratorStatus(editor, boxId, patchId) {
    const noGenMsg = formatUnwiredSocketGuidance('still_image', 'fixWithAi');
    const host = editor?.host;
    if (!host) return {available: false, reason: noGenMsg, label: '', missingSocket: 'still_image'};
    const hasGenerate = typeof host.generateStill === 'function' || typeof host.stillClient?.generate === 'function';
    if (typeof host.stillControls !== 'function') {
      return hasGenerate
        ? {available: true, reason: '', label: 'Image generator', missingSocket: null}
        : {available: false, reason: noGenMsg, label: '', missingSocket: 'still_image'};
    }
    const probeKey = `${boxId}:${patchId}`;
    if (this._stillProbeKey !== probeKey) {
      this._stillProbeKey = probeKey;
      this._stillGeneratorState = null;
      const ticket = ++this._stillProbeTicket;
      Promise.resolve(host.stillControls()).then((controls) => {
        if (ticket !== this._stillProbeTicket) return;
        const isPixels = Boolean(controls && controls.adapter === 'pixels');
        this._stillGeneratorState = isPixels && hasGenerate
          ? {available: true, reason: '', label: controls.label || 'Image generator', missingSocket: null}
          : {
              available: false,
              reason: controls && controls.adapter !== 'pixels'
                ? formatUnwiredSocketGuidance('still_image', 'fixWithAiPixelRequired')
                : noGenMsg,
              label: '',
              missingSocket: 'still_image',
            };
        if (this.target) this.render();
      }).catch((error) => {
        if (ticket !== this._stillProbeTicket) return;
        this._stillGeneratorState = {
          available: false,
          reason: error?.message || noGenMsg,
          label: '',
          missingSocket: missingSocketFromError(error),
        };
        if (this.target) this.render();
      });
    }
    if (this._stillGeneratorState) return this._stillGeneratorState;
    if (!hasGenerate) return {available: false, reason: noGenMsg, label: '', missingSocket: 'still_image'};
    return {available: false, reason: 'Checking connected still image generator…', label: '', missingSocket: null};
  }

  _activeGuide(boxId, patch) {
    const guides = guidesOf(patch);
    if (!guides.length) return null;
    const reqKey = `${boxId}:${patch.id}`;
    const selectedFrame = this._selectedGuideFrames.get(reqKey);
    const matched = Number.isInteger(selectedFrame)
      ? guides.find((g) => g.frame === selectedFrame)
      : null;
    const active = matched ?? guides[0];
    this._selectedGuideFrames.set(reqKey, active.frame);
    return active;
  }

  _kfNoteKey(boxId, patchId, frame) {
    return Number.isInteger(frame) ? `${boxId}:${patchId}:${frame}` : `${boxId}:${patchId}`;
  }

  _updateGuideAtFrame(boxId, patchId, targetFrame, updater, options = {}) {
    const live = this._resolveTarget(boxId, patchId);
    if (!live || live.readOnly) return null;
    const nextGuides = guidesOf(live.patch).map((g) => ({
      frame: g.frame,
      image: g.image ? structuredClone(g.image) : null,
      retouch_prompt: g.retouch_prompt,
    }));
    let entry = nextGuides.find((g) => g.frame === targetFrame);
    if (!entry) {
      if (options.insertIfMissing
          && Number.isInteger(targetFrame)
          && targetFrame >= live.patch.in_frame
          && targetFrame < live.patch.out_frame) {
        entry = { frame: targetFrame, image: null, retouch_prompt: '' };
        nextGuides.push(entry);
      } else {
        return null;
      }
    }
    updater(entry, nextGuides);
    nextGuides.sort((a, b) => a.frame - b.frame);
    return this._updateSpecific(boxId, patchId, { keyframe_guides: nextGuides }, options);
  }

  selectGuideFrame(frame) {
    const ctx = this._resolve();
    if (!ctx) return null;
    const guides = guidesOf(ctx.patch);
    const matched = guides.find((g) => g.frame === frame);
    if (!matched) return null;
    this._selectedGuideFrames.set(`${ctx.box.id}:${ctx.patch.id}`, matched.frame);
    this.render();
    return matched;
  }

  addGuideAnchor(preferredFrame = null) {
    const ctx = this._resolve();
    if (!ctx || ctx.readOnly) return null;
    const playhead = preferredFrame != null ? preferredFrame : clipLocalPlayhead(this, ctx.editor, ctx.boxIndex);
    const nextFrame = nextAvailableGuideFrame(ctx.patch, playhead);
    const active = this._activeGuide(ctx.box.id, ctx.patch);
    const noteKey = this._kfNoteKey(ctx.box.id, ctx.patch.id, active?.frame);
    if (nextFrame == null) {
      this._kfNotes.set(noteKey, { text: 'Every frame in this patch already has an anchor.', problem: true });
      this.render();
      return null;
    }
    const nextGuides = guidesOf(ctx.patch).map((g) => ({
      frame: g.frame,
      image: g.image ? structuredClone(g.image) : null,
      retouch_prompt: g.retouch_prompt,
    }));
    nextGuides.push({ frame: nextFrame, image: null, retouch_prompt: '' });
    nextGuides.sort((a, b) => a.frame - b.frame);
    this._selectedGuideFrames.set(`${ctx.box.id}:${ctx.patch.id}`, nextFrame);
    const updated = this._update({ keyframe_guides: nextGuides });
    return updated ? nextFrame : null;
  }

  removeGuideAnchor(frame = null) {
    const ctx = this._resolve();
    if (!ctx || ctx.readOnly) return null;
    const guides = guidesOf(ctx.patch);
    if (guides.length <= 1) return null;
    const targetFrame = Number.isInteger(frame) ? frame : this._activeGuide(ctx.box.id, ctx.patch)?.frame;
    const idx = guides.findIndex((g) => g.frame === targetFrame);
    if (idx < 0) return null;
    const nextGuides = guides
      .filter((g) => g.frame !== targetFrame)
      .map((g) => ({
        frame: g.frame,
        image: g.image ? structuredClone(g.image) : null,
        retouch_prompt: g.retouch_prompt,
      }));
    const nextSelected = nextGuides[Math.min(idx, nextGuides.length - 1)]?.frame;
    const reqKey = `${ctx.box.id}:${ctx.patch.id}`;
    if (Number.isInteger(nextSelected)) this._selectedGuideFrames.set(reqKey, nextSelected);
    else this._selectedGuideFrames.delete(reqKey);
    this._kfNotes.delete(this._kfNoteKey(ctx.box.id, ctx.patch.id, targetFrame));
    this._dismissPatchReceipt(ctx.editor, ctx.box.id, ctx.patch.id, targetFrame);
    return this._update({ keyframe_guides: nextGuides });
  }

  _pendingPatchStillReceipt(editor, boxId, patchId, frame = null) {
    const list = editor?.state?.still_requests;
    if (!Array.isArray(list) || !list.length) return null;
    for (let i = list.length - 1; i >= 0; i -= 1) {
      const item = list[i];
      if (item?.box === boxId && item?.target?.kind === 'patch_frame' && item?.target?.patch === patchId) {
        if (Number.isInteger(frame) && Number.isInteger(item?.target?.frame) && item.target.frame !== frame) {
          continue;
        }
        return item;
      }
    }
    return null;
  }

  _patchStillReceiptById(editor, boxId, patchId, promptId, frame = null) {
    if (!promptId) return this._pendingPatchStillReceipt(editor, boxId, patchId, frame);
    const list = editor?.state?.still_requests;
    if (!Array.isArray(list) || !list.length) return null;
    for (let i = list.length - 1; i >= 0; i -= 1) {
      const item = list[i];
      if (item?.prompt_id === promptId && item?.box === boxId
          && item?.target?.kind === 'patch_frame' && item?.target?.patch === patchId) {
        return item;
      }
    }
    return null;
  }

  _dismissPatchReceipt(editor, boxId, patchId, frame = null) {
    const noteKey = this._kfNoteKey(boxId, patchId, frame);
    const latest = this._pendingPatchStillReceipt(editor, boxId, patchId, frame);
    if (latest?.prompt_id && ['complete', 'failed', 'cancelled'].includes(latest.state)) {
      this._kfDismissedReceipts.set(noteKey, latest.prompt_id);
    }
  }

  async _extractFrame(editor, boxId, frame) {
    const payload = {
      name: editor.host?.sequenceName?.() ?? '',
      timeline: model.serialize(editor.state),
      box: boxId,
      frame,
    };
    let res;
    if (typeof editor.host?.extractPatchFrame === 'function') {
      res = await editor.host.extractPatchFrame(payload);
    } else if (typeof globalThis.fetch === 'function') {
      const resp = await globalThis.fetch('/h3c/patches/extract-frame', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(payload),
      });
      res = await resp.json();
    } else {
      throw new Error('Frame extraction is unavailable right now. Check that ComfyUI is running and try again.');
    }
    if (!res?.ok || !res.file?.filename) {
      throw new Error(res?.error || `Could not extract frame f${frame}.`);
    }
    return res;
  }

  setGuideFrameFromPlayhead() {
    const ctx = this._resolve();
    if (!ctx || ctx.readOnly) return null;
    const active = this._activeGuide(ctx.box.id, ctx.patch);
    if (!active) return null;
    const local = clipLocalPlayhead(this, ctx.editor, ctx.boxIndex);
    const noteKey = this._kfNoteKey(ctx.box.id, ctx.patch.id, active.frame);
    if (local == null) {
      this._kfNotes.set(noteKey, {text: 'Move the playhead inside this clip first.', problem: true});
      this.render();
      return null;
    }
    const clamped = Math.max(ctx.patch.in_frame, Math.min(ctx.patch.out_frame - 1, local));
    const guides = guidesOf(ctx.patch);
    if (clamped !== active.frame && guides.some((g) => g.frame === clamped)) {
      this._kfNotes.set(noteKey, {text: `Anchor already exists at frame f${clamped}.`, problem: true});
      this.render();
      return null;
    }
    this._kfNotes.delete(noteKey);
    this._dismissPatchReceipt(ctx.editor, ctx.box.id, ctx.patch.id, active.frame);
    this._selectedGuideFrames.set(`${ctx.box.id}:${ctx.patch.id}`, clamped);
    return this._updateGuideAtFrame(ctx.box.id, ctx.patch.id, active.frame, (entry) => {
      entry.frame = clamped;
    });
  }

  async downloadGuideFrame() {
    const ctx = this._resolve();
    if (!ctx || this._kfBusy) return null;
    const active = this._activeGuide(ctx.box.id, ctx.patch);
    if (!active) return null;
    const reqBoxId = ctx.box.id;
    const reqPatchId = ctx.patch.id;
    const k = active.frame;
    const noteKey = this._kfNoteKey(reqBoxId, reqPatchId, k);
    const clipNum = ctx.boxIndex + 1;
    const ticket = ++this._kfTicket;
    this._kfBusy = true;
    this._kfNotes.set(noteKey, {text: `Extracting frame f${k}…`, problem: false});
    this.render();
    try {
      const extracted = await this._extractFrame(ctx.editor, reqBoxId, k);
      const url = ctx.editor.host?.viewUrl?.(extracted.file) ?? defaultViewUrl(extracted.file);
      const anchor = el('a');
      anchor.href = url;
      anchor.download = `clip_${clipNum}_f${k}.png`;
      anchor.rel = 'noopener';
      anchor.style.display = 'none';
      document.body?.append?.(anchor);
      anchor.click();
      anchor.remove?.();
      this._kfNotes.set(noteKey, {text: `Downloaded frame f${k}.`, problem: false});
      return extracted.file;
    } catch (error) {
      this._kfNotes.set(noteKey, {text: formatUserError(error, 'Could not extract frame. Try again.'), problem: true});
      return null;
    } finally {
      if (ticket === this._kfTicket) this._kfBusy = false;
      this.render();
    }
  }

  async fixStillFrame() {
    const ctx = this._resolve();
    if (!ctx || ctx.readOnly || this._kfBusy) return null;
    const active = this._activeGuide(ctx.box.id, ctx.patch);
    if (!active) return null;
    const reqBoxId = ctx.box.id;
    const reqPatchId = ctx.patch.id;
    const k = active.frame;
    const noteKey = this._kfNoteKey(reqBoxId, reqPatchId, k);
    const hasGenerate = typeof ctx.editor.host?.generateStill === 'function'
      || typeof ctx.editor.host?.stillClient?.generate === 'function';
    if (!hasGenerate) {
      this._kfNotes.set(noteKey, {
        text: formatUnwiredSocketGuidance('still_image', 'fixWithAi'),
        problem: true,
        missingSocket: 'still_image',
      });
      this.render();
      return null;
    }
    const typedPrompt = String(active.retouch_prompt ?? '').trim();
    const prompt = typedPrompt || String(ctx.patch.prompt ?? '').trim() || String(ctx.box.prompt ?? '').trim();
    const ticket = ++this._kfTicket;
    this._kfBusy = true;
    this._kfDismissedReceipts.delete(noteKey);
    this._kfNotes.set(noteKey, {text: `Extracting frame f${k}…`, problem: false});
    this.render();
    try {
      const extracted = await this._extractFrame(ctx.editor, reqBoxId, k);
      const live = this._resolveTarget(reqBoxId, reqPatchId);
      if (!live) return null;
      const resolvedSpatialMask = live.patch.spatial_mask
        ? model.resolveSpatialMaskAtFrame(live.patch.spatial_mask, k)
        : null;
      const target = {
        kind: 'patch_frame',
        patch: reqPatchId,
        frame: k,
        source_file: structuredClone(extracted.file),
        ...(resolvedSpatialMask ? { spatial_mask: resolvedSpatialMask } : {}),
      };
      const request = {
        box: reqBoxId,
        target,
        frame: k,
        prompt,
        seed: live.patch.seed ?? model.newSeed(),
        source: null,
      };
      this._kfNotes.set(noteKey, {text: `Generating fixed guide still for f${k}…`, problem: false});
      if (this.target?.boxId === reqBoxId && this.target?.patchId === reqPatchId) this.render();

      const receipt = typeof live.editor.host?.generateStill === 'function'
        ? await live.editor.host.generateStill(request)
        : await live.editor.host.stillClient.generate(request);

      const after = this._resolveTarget(reqBoxId, reqPatchId);
      const liveReceipt = after && receipt?.prompt_id
        ? this._patchStillReceiptById(after.editor, reqBoxId, reqPatchId, receipt.prompt_id, k)
        : null;
      const effectiveReceipt = liveReceipt ?? receipt;
      if (effectiveReceipt?.state === 'complete') {
        const file = effectiveReceipt.images?.[0]?.file ?? null;
        const existingGuide = after ? guidesOf(after.patch).find((g) => g.frame === k) : null;
        if (after && file && JSON.stringify(existingGuide?.image ?? null) !== JSON.stringify(file)) {
          this._updateGuideAtFrame(reqBoxId, reqPatchId, k, (entry) => {
            entry.image = structuredClone(file);
          }, { insertIfMissing: true });
        }
        this._kfNotes.set(noteKey, {text: `Guide still ready for f${k}.`, problem: false});
      } else if (effectiveReceipt?.state === 'failed' || effectiveReceipt?.state === 'cancelled') {
        this._kfNotes.set(noteKey, {
          text: effectiveReceipt.error
            ? formatUserError(effectiveReceipt.error, `Still generation ${effectiveReceipt.state}.`)
            : `Still generation ${effectiveReceipt.state}.`,
          problem: true,
        });
      } else {
        this._kfNotes.set(noteKey, {
          fromReceipt: true,
          promptId: effectiveReceipt?.prompt_id ?? null,
          frame: k,
          text: `Still generation ${effectiveReceipt?.state || 'queued'} — will attach automatically when complete.`,
          problem: false,
        });
      }
      return receipt;
    } catch (error) {
      this._kfNotes.set(noteKey, {text: formatUserError(error, 'Could not generate guide still. Try again.'), problem: true});
      return null;
    } finally {
      if (ticket === this._kfTicket) this._kfBusy = false;
      this.render();
    }
  }

  async uploadRetouchedStill(fileObj) {
    if (!fileObj) return null;
    const ctx = this._resolve();
    if (!ctx || ctx.readOnly || this._kfBusy) return null;
    const active = this._activeGuide(ctx.box.id, ctx.patch);
    if (!active) return null;
    const reqBoxId = ctx.box.id;
    const reqPatchId = ctx.patch.id;
    const targetFrame = active.frame;
    const noteKey = this._kfNoteKey(reqBoxId, reqPatchId, targetFrame);
    const ticket = ++this._kfTicket;
    this._kfBusy = true;
    this._kfNotes.set(noteKey, {text: 'Uploading retouched still…', problem: false});
    this.render();
    try {
      let imported;
      if (typeof ctx.editor.host?.importGuide === 'function') {
        imported = await ctx.editor.host.importGuide(fileObj);
      } else if (typeof globalThis.fetch === 'function') {
        const form = new FormData();
        form.append('image', fileObj);
        const resp = await globalThis.fetch('/h3c/stills/import', {method: 'POST', body: form});
        const data = await resp.json();
        if (!resp.ok || !data?.ok || !data.file?.filename) {
          throw new Error(data?.error || 'Could not import the retouched still.');
        }
        imported = data.file;
      } else {
        throw new Error('Still upload is unavailable right now. Check that ComfyUI is running and try again.');
      }
      if (!imported?.filename) throw new Error('Imported still descriptor is missing filename.');
      const live = this._resolveTarget(reqBoxId, reqPatchId);
      if (live) {
        this._dismissPatchReceipt(live.editor, reqBoxId, reqPatchId, targetFrame);
        this._updateGuideAtFrame(reqBoxId, reqPatchId, targetFrame, (entry) => {
          entry.image = structuredClone(imported);
        }, { insertIfMissing: true });
      }
      this._kfNotes.set(noteKey, {text: 'Uploaded retouched guide still.', problem: false});
      return imported;
    } catch (error) {
      this._kfNotes.set(noteKey, {text: formatUserError(error, 'Could not upload guide still. Try again.'), problem: true});
      return null;
    } finally {
      if (ticket === this._kfTicket) this._kfBusy = false;
      this.render();
    }
  }

  // --- Spatial Mask Editor Overlay & Upload ---

  _maskFileKey(file) {
    if (!file?.filename) return null;
    return `${file.type ?? 'output'}:${file.subfolder ?? ''}:${file.filename}`;
  }

  _resetMaskCanvasState({resetParams = true} = {}) {
    this._maskLoadTicket += 1;
    this._maskStrokes = [];
    this._maskRedoStrokes = [];
    this._maskSavedDepth = 0;
    this._maskDirty = false;
    this._maskDrawing = false;
    this._maskDragStart = null;
    this._maskDragCurrent = null;
    this._maskKeyStrokeActive = false;
    this._maskBaseImage = null;
    this._maskBaseFileKey = null;
    this._maskBaseBbox = null;
    this._maskBaseTransform = null;
    this._clearMaskUnsavedPrompt();
    if (resetParams) {
      this._maskFeatherPx = 12;
      this._maskDilationPx = 0;
      this._maskInvert = false;
    }
    if (this._maskCanvasEl) this._redrawMaskCanvas();
    if (this._maskReticleCanvasEl) this._redrawMaskReticle();
    this._syncMaskToolbarState();
  }

  _resolveMaskBaseSpec(ctx, existing, keyframeFrame = null) {
    if (!existing?.file) return {file: null, transform: null};
    if (!Number.isInteger(keyframeFrame)) {
      return {file: existing.file, transform: null};
    }
    const hasKeyframes = Array.isArray(existing.keyframes) && existing.keyframes.length > 0;
    if (!hasKeyframes) {
      return {file: existing.file, transform: null};
    }
    const resolved = model.resolveSpatialMaskAtFrame(existing, keyframeFrame);
    const rkf = resolved?.keyframes?.[0] ?? null;
    return {
      file: resolved?.file ?? existing.file,
      transform: rkf
        ? {
            tx: Number(rkf.tx ?? 0),
            ty: Number(rkf.ty ?? 0),
            sx: Number(rkf.sx ?? 1),
            sy: Number(rkf.sy ?? 1),
            rot_deg: Number(rkf.rot_deg ?? 0),
          }
        : null,
    };
  }

  _loadExistingMaskBase(ctx, existing, {keyframeFrame = null} = {}) {
    const spec = this._resolveMaskBaseSpec(ctx, existing, keyframeFrame);
    const file = spec.file;
    const fileKey = this._maskFileKey(file);
    if (!fileKey) {
      this._maskLoadTicket += 1;
      this._maskBaseImage = null;
      this._maskBaseFileKey = null;
      this._maskBaseBbox = null;
      this._maskBaseTransform = null;
      return;
    }
    this._maskBaseBbox = Array.isArray(existing.bbox) && existing.bbox.length === 4
      ? existing.bbox.map((v) => Number(v))
      : null;
    this._maskBaseTransform = spec.transform;
    if (this._maskBaseImage && this._maskBaseFileKey === fileKey) return;
    const reqKey = `${ctx.box.id}:${ctx.patch.id}`;
    const ticket = ++this._maskLoadTicket;
    this._maskBaseImage = null;
    this._maskBaseFileKey = null;
    const url = ctx.editor.host?.viewUrl?.(file) ?? defaultViewUrl(file);
    if (!url || typeof globalThis.Image !== 'function') return;
    const img = new globalThis.Image();
    img.crossOrigin = 'anonymous';
    img.onload = () => {
      if (ticket !== this._maskLoadTicket || !this._maskOpen || this._targetKey() !== reqKey) return;
      this._maskBaseImage = img;
      this._maskBaseFileKey = fileKey;
      this._redrawMaskCanvas();
      this._syncMaskToolbarState();
    };
    img.onerror = () => {
      if (ticket !== this._maskLoadTicket) return;
      this._maskBaseImage = null;
      this._maskBaseFileKey = null;
      this._syncMaskToolbarState();
    };
    img.src = url;
  }

  _stageVideo() {
    if (this.studio?._isSequenceMounted?.()) {
      const slot = this.studio.sequencePlayer?._activeSlot?.() ?? null;
      if (slot) return slot;
    }
    const active = this.studio?.activeVideo?.();
    if (active) return active;
    const videos = this.studio?.stage?.querySelectorAll?.('video') ?? [];
    for (const v of videos) {
      if (!v.classList?.contains?.('h3cx-live')) return v;
    }
    return null;
  }

  _maskCanvasDims() {
    const stageVideo = this._stageVideo();
    const vw = Number(stageVideo?.videoWidth) || 0;
    const vh = Number(stageVideo?.videoHeight) || 0;
    if (vw >= 16 && vh >= 16) return {width: vw, height: vh};
    return {width: 640, height: 360};
  }

  _detachMaskVideoMetadataListener() {
    if (this._maskVideoMetaTarget && this._onMaskVideoMeta) {
      this._maskVideoMetaTarget.removeEventListener?.('loadedmetadata', this._onMaskVideoMeta);
    }
    this._maskVideoMetaTarget = null;
    this._onMaskVideoMeta = null;
  }

  _resizeMaskCanvas(vw, vh) {
    if (!(vw >= 16 && vh >= 16)) return false;
    const canvas = this._maskCanvasEl;
    const reticle = this._maskReticleCanvasEl;
    if (!canvas) return false;
    const oldW = Number(canvas.width) || 640;
    const oldH = Number(canvas.height) || 360;
    if (oldW === vw && oldH === vh && (!reticle || (reticle.width === vw && reticle.height === vh))) {
      return false;
    }
    const scaleX = oldW > 0 ? vw / oldW : 1;
    const scaleY = oldH > 0 ? vh / oldH : 1;
    if ((this._maskStrokes.length || this._maskRedoStrokes.length) && (scaleX !== 1 || scaleY !== 1)) {
      const rScale = Math.min(scaleX, scaleY);
      const scaleList = (list) => {
        for (const stroke of list) {
          if (stroke.tool === 'rect') {
            stroke.x *= scaleX;
            stroke.y *= scaleY;
            stroke.w *= scaleX;
            stroke.h *= scaleY;
          } else if (Array.isArray(stroke.points)) {
            stroke.radius = Math.max(1, (Number(stroke.radius) || 12) * rScale);
            for (const pt of stroke.points) {
              pt.x *= scaleX;
              pt.y *= scaleY;
            }
          }
        }
      };
      scaleList(this._maskStrokes);
      scaleList(this._maskRedoStrokes);
    }
    if (this._maskCursor && (scaleX !== 1 || scaleY !== 1)) {
      this._maskCursor = {
        x: Math.round(this._maskCursor.x * scaleX),
        y: Math.round(this._maskCursor.y * scaleY),
      };
    }
    canvas.width = vw;
    canvas.height = vh;
    if (reticle) {
      reticle.width = vw;
      reticle.height = vh;
    }
    this._ensureMaskCursor();
    this._redrawMaskCanvas();
    this._redrawMaskReticle();
    return true;
  }

  _resolveMaskStageRefEl() {
    const stageVideo = this._stageVideo();
    if (this.studio?._isSequenceMounted?.()) {
      return this.studio.sequencePlayer?._stage
        ?? this.studio.sequencePlayer?.root?.querySelector?.('.h3csp-stage')
        ?? stageVideo
        ?? null;
    }
    if (this.studio?._isVideoStageMounted?.()) {
      return this.studio.videoStage?._stage
        ?? this.studio.videoStage?.root?.querySelector?.('.h3csv-stage')
        ?? stageVideo
        ?? null;
    }
    return this.studio?.videoStage?._stage
      ?? this.studio?.sequencePlayer?._stage
      ?? stageVideo
      ?? null;
  }

  _clearMaskCanvasWrapRect() {
    const wrap = this._maskCanvasWrapEl;
    if (!wrap?.style) return;
    wrap.style.position = '';
    wrap.style.left = '';
    wrap.style.top = '';
    wrap.style.right = '';
    wrap.style.bottom = '';
    wrap.style.width = '';
    wrap.style.height = '';
  }

  _detachMaskLayoutListeners() {
    if (this._maskResizeObserver) {
      try { this._maskResizeObserver.disconnect?.(); } catch { /* ignore */ }
      this._maskResizeObserver = null;
    }
    this._maskObservedStageEl = null;
    this._maskObservedRefEl = null;
    if (this._onMaskWindowResize && typeof window !== 'undefined' && typeof window.removeEventListener === 'function') {
      try { window.removeEventListener('resize', this._onMaskWindowResize); } catch { /* ignore */ }
    }
    this._onMaskWindowResize = null;
  }

  _syncMaskLayoutObservers(stageEl, refEl) {
    if (typeof globalThis.ResizeObserver === 'function') {
      if (!this._maskResizeObserver) {
        this._maskResizeObserver = new globalThis.ResizeObserver(() => {
          if (this._maskOpen) this._alignMaskCanvasWrap();
        });
      }
      if (this._maskObservedStageEl !== stageEl) {
        if (this._maskObservedStageEl) this._maskResizeObserver.unobserve?.(this._maskObservedStageEl);
        if (stageEl) this._maskResizeObserver.observe?.(stageEl);
        this._maskObservedStageEl = stageEl ?? null;
      }
      if (this._maskObservedRefEl !== refEl) {
        if (this._maskObservedRefEl && this._maskObservedRefEl !== this._maskObservedStageEl) {
          this._maskResizeObserver.unobserve?.(this._maskObservedRefEl);
        }
        if (refEl && refEl !== stageEl) this._maskResizeObserver.observe?.(refEl);
        this._maskObservedRefEl = refEl ?? null;
      }
    }
    if (!this._onMaskWindowResize && typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
      this._onMaskWindowResize = () => {
        if (this._maskOpen) this._alignMaskCanvasWrap();
      };
      window.addEventListener('resize', this._onMaskWindowResize);
    }
  }

  _alignMaskCanvasWrap() {
    const wrap = this._maskCanvasWrapEl;
    if (!wrap?.style) return;
    const stageEl = this.studio?.stage ?? null;
    const mountedOnStage = Boolean(
      this._maskOpen
      && stageEl
      && this._maskOverlayEl?.parentNode === stageEl,
    );
    if (!mountedOnStage) {
      this._detachMaskLayoutListeners();
      this._clearMaskCanvasWrapRect();
      return;
    }
    const refEl = this._resolveMaskStageRefEl();
    this._syncMaskLayoutObservers(stageEl, refEl);
    const stageRect = typeof stageEl.getBoundingClientRect === 'function'
      ? stageEl.getBoundingClientRect()
      : null;
    const refRect = refEl && typeof refEl.getBoundingClientRect === 'function'
      ? refEl.getBoundingClientRect()
      : null;
    if (
      stageRect && refRect
      && stageRect.width > 0 && stageRect.height > 0
      && refRect.width > 0 && refRect.height > 0
    ) {
      const borderLeft = Number(stageEl.clientLeft) || 0;
      const borderTop = Number(stageEl.clientTop) || 0;
      wrap.style.position = 'absolute';
      wrap.style.left = `${refRect.left - stageRect.left - borderLeft}px`;
      wrap.style.top = `${refRect.top - stageRect.top - borderTop}px`;
      wrap.style.right = 'auto';
      wrap.style.bottom = 'auto';
      wrap.style.width = `${refRect.width}px`;
      wrap.style.height = `${refRect.height}px`;
    } else {
      this._clearMaskCanvasWrapRect();
    }
  }

  _attachMaskVideoMetadataListener() {
    this._detachMaskVideoMetadataListener();
    const stageVideo = this._stageVideo();
    if (!stageVideo || typeof stageVideo.addEventListener !== 'function') return;
    const onMeta = () => {
      if (!this._maskOpen) {
        this._detachMaskVideoMetadataListener();
        return;
      }
      const nextW = Number(stageVideo.videoWidth) || 0;
      const nextH = Number(stageVideo.videoHeight) || 0;
      if (nextW >= 16 && nextH >= 16) {
        this._detachMaskVideoMetadataListener();
        this._resizeMaskCanvas(nextW, nextH);
      }
      this._alignMaskCanvasWrap();
    };
    this._maskVideoMetaTarget = stageVideo;
    this._onMaskVideoMeta = onMeta;
    stageVideo.addEventListener('loadedmetadata', onMeta);
  }

  _announceMask(message) {
    if (!this._maskLiveEl) return;
    setText(this._maskLiveEl, message ?? '');
  }

  _ensureMaskCursor() {
    const canvas = this._maskCanvasEl;
    const width = canvas?.width || 640;
    const height = canvas?.height || 360;
    if (!this._maskCursor) {
      this._maskCursor = {x: Math.round(width / 2), y: Math.round(height / 2)};
    } else {
      this._maskCursor = {
        x: Math.max(0, Math.min(width, Math.round(this._maskCursor.x))),
        y: Math.max(0, Math.min(height, Math.round(this._maskCursor.y))),
      };
    }
    return this._maskCursor;
  }

  _redrawMaskReticle() {
    const reticle = this._maskReticleCanvasEl;
    if (!reticle) return;
    const ctx2d = typeof reticle.getContext === 'function' ? reticle.getContext('2d') : null;
    if (!ctx2d) return;
    ctx2d.clearRect?.(0, 0, reticle.width, reticle.height);
    if (!this._maskCanvasFocused || !this._maskOpen) return;
    const pt = this._ensureMaskCursor();
    const radius = Math.max(4, Number(this._maskBrushSize) || 28);
    ctx2d.save?.();
    ctx2d.strokeStyle = this._maskKeyStrokeActive ? '#7ec699' : '#8fbcff';
    ctx2d.lineWidth = 2;
    ctx2d.setLineDash?.(this._maskKeyStrokeActive ? [] : [4, 3]);
    if (this._maskTool === 'rect') {
      const half = radius;
      const rx = Math.max(0, Math.min(reticle.width - 1, pt.x - half));
      const ry = Math.max(0, Math.min(reticle.height - 1, pt.y - half));
      const rw = Math.min(reticle.width - rx, half * 2);
      const rh = Math.min(reticle.height - ry, half * 2);
      ctx2d.strokeRect?.(rx, ry, rw, rh);
    } else {
      ctx2d.beginPath?.();
      ctx2d.arc?.(pt.x, pt.y, radius, 0, Math.PI * 2);
      ctx2d.stroke?.();
    }
    ctx2d.setLineDash?.([]);
    ctx2d.beginPath?.();
    ctx2d.moveTo?.(Math.max(0, pt.x - 10), pt.y);
    ctx2d.lineTo?.(Math.min(reticle.width, pt.x + 10), pt.y);
    ctx2d.moveTo?.(pt.x, Math.max(0, pt.y - 10));
    ctx2d.lineTo?.(pt.x, Math.min(reticle.height, pt.y + 10));
    ctx2d.stroke?.();
    ctx2d.restore?.();
  }

  _lastMaskClearIndex() {
    for (let i = this._maskStrokes.length - 1; i >= 0; i -= 1) {
      if (this._maskStrokes[i]?.tool === 'clear') return i;
    }
    return -1;
  }

  _hasVisibleMaskContent() {
    const clearIdx = this._lastMaskClearIndex();
    if (clearIdx < 0 && (this._maskBaseImage || this._maskBaseBbox)) return true;
    return this._maskStrokes.length > clearIdx + 1;
  }

  _pushMaskStroke(stroke) {
    if (this._maskSavedDepth > this._maskStrokes.length) {
      this._maskSavedDepth = -1;
    }
    this._maskStrokes.push(stroke);
    this._maskRedoStrokes = [];
    this._maskDirty = true;
    if (this._maskPendingExit) this._clearMaskUnsavedPrompt();
    this._syncMaskToolbarState();
  }

  _strokeAnnouncementName(stroke) {
    if (!stroke) return 'stroke';
    if (stroke.tool === 'clear') return 'canvas clear';
    if (stroke.tool === 'rect') return 'rectangle stroke';
    if (stroke.tool === 'eraser') return 'eraser stroke';
    return 'brush stroke';
  }

  undoMaskStroke() {
    if (!this._maskOpen || this._maskBusy || !this._maskStrokes.length) return false;
    if (this._resolve()?.readOnly) return false;
    this._maskDrawing = false;
    this._maskDragStart = null;
    this._maskDragCurrent = null;
    this._maskKeyStrokeActive = false;
    if (this._maskPendingExit) this._clearMaskUnsavedPrompt();
    const stroke = this._maskStrokes.pop();
    if (stroke.tool === 'clear') {
      this._maskBaseImage = stroke.prevBaseImage ?? null;
      this._maskBaseFileKey = stroke.prevBaseFileKey ?? null;
      this._maskBaseBbox = Array.isArray(stroke.prevBaseBbox) ? [...stroke.prevBaseBbox] : null;
      this._maskBaseTransform = stroke.prevBaseTransform ? {...stroke.prevBaseTransform} : null;
    }
    this._maskRedoStrokes.push(stroke);
    this._maskDirty = this._maskStrokes.length !== this._maskSavedDepth;
    this._redrawMaskCanvas();
    this._redrawMaskReticle();
    this._syncMaskToolbarState();
    this._announceMask(`Undid ${this._strokeAnnouncementName(stroke)}.`);
    return true;
  }

  redoMaskStroke() {
    if (!this._maskOpen || this._maskBusy || !this._maskRedoStrokes.length) return false;
    if (this._resolve()?.readOnly) return false;
    this._maskDrawing = false;
    this._maskDragStart = null;
    this._maskDragCurrent = null;
    this._maskKeyStrokeActive = false;
    if (this._maskPendingExit) this._clearMaskUnsavedPrompt();
    const stroke = this._maskRedoStrokes.pop();
    if (stroke.tool === 'clear') {
      stroke.prevBaseImage = this._maskBaseImage;
      stroke.prevBaseFileKey = this._maskBaseFileKey;
      stroke.prevBaseBbox = Array.isArray(this._maskBaseBbox) ? [...this._maskBaseBbox] : null;
      stroke.prevBaseTransform = this._maskBaseTransform ? {...this._maskBaseTransform} : null;
      this._maskBaseImage = null;
      this._maskBaseFileKey = null;
      this._maskBaseBbox = null;
      this._maskBaseTransform = null;
    }
    this._maskStrokes.push(stroke);
    this._maskDirty = this._maskStrokes.length !== this._maskSavedDepth;
    this._redrawMaskCanvas();
    this._redrawMaskReticle();
    this._syncMaskToolbarState();
    this._announceMask(`Redid ${this._strokeAnnouncementName(stroke)}.`);
    return true;
  }

  _clearMaskUnsavedPrompt() {
    this._maskPendingExit = null;
    this._maskConfirmReturnFocus = null;
    if (this._maskConfirmEl) this._maskConfirmEl.hidden = true;
  }

  _requestMaskExit(pendingExit) {
    this._maskPendingExit = pendingExit;
    const active = typeof document !== 'undefined' ? document.activeElement : null;
    if (active && this._maskOverlayEl?.contains?.(active) && !this._maskConfirmEl?.contains?.(active)) {
      this._maskConfirmReturnFocus = active;
    } else if (!this._maskConfirmReturnFocus) {
      this._maskConfirmReturnFocus = this._maskOverlayToolButtons.get(this._maskTool) ?? this._maskCanvasEl ?? null;
    }
    if (this._maskConfirmEl) {
      this._maskConfirmEl.hidden = false;
    }
    this._syncMaskToolbarState();
    this._maskConfirmSaveBtn?.focus?.();
    this._announceMask('Unsaved mask strokes. Choose Save and close, Discard, or Keep editing.');
  }

  _dismissMaskUnsavedPrompt({announce = true} = {}) {
    const returnFocus = this._maskConfirmReturnFocus;
    this._clearMaskUnsavedPrompt();
    this._syncMaskToolbarState();
    const fallback = this._maskOverlayToolButtons.get(this._maskTool) ?? this._maskCanvasEl ?? this._maskOverlayEl;
    if (returnFocus && !returnFocus.disabled && this._maskOverlayEl?.contains?.(returnFocus)) {
      returnFocus.focus?.();
    } else {
      fallback?.focus?.();
    }
    if (announce) this._announceMask('Continuing mask editing.');
  }

  _executePendingMaskExit(pending) {
    if (pending?.type === 'switch') {
      this.show(pending.boxId, pending.patchId, {force: true});
    } else if (pending?.type === 'inspect') {
      this.closeMaskEditor({restoreFocus: false, force: true, discardDirty: true});
      if (pending.target?.kind !== 'patch') {
        this._resetMaskCanvasState({resetParams: true});
      }
      this.studio?.inspect?.(pending.target);
    } else if (pending?.type === 'paintKeyframe') {
      this.paintMaskKeyframe(pending.frame, {force: true});
    } else if (pending?.type === 'selectKeyframe') {
      this.selectMaskKeyframe(pending.frame, {force: true});
    } else if (pending?.type === 'removeKeyframe') {
      this.removeMaskKeyframe(pending.frame, {force: true});
    } else {
      this.closeMaskEditor({
        restoreFocus: pending?.restoreFocus ?? true,
        keepBaseTake: pending?.keepBaseTake ?? false,
        force: true,
        discardDirty: true,
      });
    }
  }

  async _confirmMaskSaveAndClose() {
    if (this._maskBusy) return false;
    const pending = this._maskPendingExit;
    const saved = await this.saveSpatialMask();
    if (!saved) {
      this._announceMask('Could not save spatial mask. Unsaved strokes were kept.');
      return false;
    }
    this._clearMaskUnsavedPrompt();
    this._executePendingMaskExit(pending);
    return true;
  }

  _confirmMaskDiscardAndClose() {
    if (this._maskBusy) return false;
    const pending = this._maskPendingExit;
    this._resetMaskCanvasState({resetParams: false});
    this._executePendingMaskExit(pending);
    return true;
  }

  _syncMaskToolbarState() {
    const activeBefore = typeof document !== 'undefined' ? document.activeElement : null;
    const ctx = this._resolve();
    const existingMask = ctx?.patch?.spatial_mask;
    const readOnly = Boolean(ctx?.readOnly);
    const busy = Boolean(this._maskBusy);
    if (this._maskUndoBtn) {
      this._maskUndoBtn.disabled = readOnly || busy || !this._maskStrokes.length;
    }
    if (this._maskRedoBtn) {
      this._maskRedoBtn.disabled = readOnly || busy || !this._maskRedoStrokes.length;
    }
    if (this._maskOverlayClearBtn) {
      this._maskOverlayClearBtn.disabled = readOnly || busy || !this._hasVisibleMaskContent();
    }
    if (this._maskSaveOverlayBtn) {
      this._maskSaveOverlayBtn.disabled = readOnly || busy;
    }
    if (this._maskUnsavedEl) {
      this._maskUnsavedEl.hidden = !this._maskDirty;
    }
    if (this._maskConfirmEl) {
      if (!this._maskDirty && this._maskPendingExit) {
        this._clearMaskUnsavedPrompt();
      }
      this._maskConfirmEl.hidden = !this._maskPendingExit;
    }
    if (this._maskConfirmSaveBtn) this._maskConfirmSaveBtn.disabled = readOnly || busy;
    if (this._maskConfirmDiscardBtn) this._maskConfirmDiscardBtn.disabled = busy;
    if (this._maskConfirmKeepBtn) this._maskConfirmKeepBtn.disabled = busy;
    if (this.maskClearBtn) {
      this.maskClearBtn.disabled = readOnly || busy || (!existingMask && !this._hasVisibleMaskContent());
    }
    if (this._maskOpen && activeBefore && activeBefore.disabled && this._maskOverlayEl?.contains?.(activeBefore)) {
      const nextFocus = activeBefore === this._maskUndoBtn && this._maskRedoBtn && !this._maskRedoBtn.disabled
        ? this._maskRedoBtn
        : activeBefore === this._maskRedoBtn && this._maskUndoBtn && !this._maskUndoBtn.disabled
          ? this._maskUndoBtn
          : (this._maskOverlayToolButtons.get(this._maskTool) ?? this._maskCanvasEl);
      nextFocus?.focus?.();
    }
  }

  _paintMaskAtCursor({toggleContinuous = false} = {}) {
    const canvas = this._maskCanvasEl;
    if (!canvas) return;
    const pt = {...this._ensureMaskCursor()};
    const radius = Math.max(2, Number(this._maskBrushSize) || 28);
    if (this._maskTool === 'rect') {
      const x = Math.max(0, Math.min(canvas.width - 1, Math.round(pt.x - radius)));
      const y = Math.max(0, Math.min(canvas.height - 1, Math.round(pt.y - radius)));
      const w = Math.max(1, Math.min(canvas.width - x, radius * 2));
      const h = Math.max(1, Math.min(canvas.height - y, radius * 2));
      this._pushMaskStroke({tool: 'rect', x, y, w, h});
      this._redrawMaskCanvas();
      this._announceMask(`Painted rectangle at X ${x}, Y ${y}, ${w} by ${h} pixels.`);
      return;
    }
    if (toggleContinuous && this._maskKeyStrokeActive) {
      this._maskKeyStrokeActive = false;
      this._redrawMaskReticle();
      this._announceMask(`Stopped continuous ${this._maskTool} stroke at X ${pt.x}, Y ${pt.y}.`);
      return;
    }
    this._pushMaskStroke({
      tool: this._maskTool,
      radius,
      points: [pt],
    });
    if (toggleContinuous) this._maskKeyStrokeActive = true;
    this._redrawMaskCanvas();
    this._redrawMaskReticle();
    this._announceMask(
      toggleContinuous
        ? `Started continuous ${this._maskTool} stroke at X ${pt.x}, Y ${pt.y}.`
        : `Painted ${this._maskTool} dab at X ${pt.x}, Y ${pt.y}.`,
    );
  }

  _syncMaskClearButtonState() {
    this._syncMaskToolbarState();
  }

  applyMaskRectPercent(xPct, yPct, wPct, hPct, presetLabel = null) {
    const canvas = this._maskCanvasEl;
    if (!canvas) return false;
    const clampPct = (v, fallback) => {
      const n = Number(v);
      return Number.isFinite(n) ? Math.max(0, Math.min(100, n)) : fallback;
    };
    const xp = clampPct(xPct, 0);
    const yp = clampPct(yPct, 0);
    const wp = clampPct(wPct, 0);
    const hp = clampPct(hPct, 0);
    if (this._maskRectInputs) {
      this._maskRectInputs.x.value = String(Math.round(xp));
      this._maskRectInputs.y.value = String(Math.round(yp));
      this._maskRectInputs.w.value = String(Math.round(wp));
      this._maskRectInputs.h.value = String(Math.round(hp));
    }
    const width = canvas.width || 640;
    const height = canvas.height || 360;
    const x = Math.max(0, Math.min(width, Math.round((xp / 100) * width)));
    const y = Math.max(0, Math.min(height, Math.round((yp / 100) * height)));
    const rawW = Math.round((wp / 100) * width);
    const rawH = Math.round((hp / 100) * height);
    const w = Math.max(0, Math.min(width - x, rawW));
    const h = Math.max(0, Math.min(height - y, rawH));
    if (w < 1 || h < 1) {
      this._announceMask('Rectangle width and height must be greater than 0.');
      return false;
    }
    this._pushMaskStroke({tool: 'rect', x, y, w, h});
    this._redrawMaskCanvas();
    const regionDesc = presetLabel
      ? `Applied ${presetLabel} mask region (${Math.round(xp)}%, ${Math.round(yp)}%, ${Math.round(wp)}% by ${Math.round(hp)}%).`
      : `Applied rectangle mask at X ${Math.round(xp)}%, Y ${Math.round(yp)}%, width ${Math.round(wp)}%, height ${Math.round(hp)}%.`;
    this._announceMask(regionDesc);
    return true;
  }

  _hasBlockingDialogAboveMask(eventTarget = null) {
    const layers = getActiveModalLayers();
    if (layers.length > 0 && layers.at(-1) !== this._maskFocusManager) return true;
    const overlay = this._maskOverlayEl;
    const isBlockingDialog = (node) => {
      if (!node || String(node.tagName ?? '').toUpperCase() !== 'DIALOG') return false;
      if (!node.open && node.getAttribute?.('open') == null) return false;
      if (overlay && (node === overlay || node.contains?.(overlay))) return false;
      return true;
    };
    const checkAncestors = (start) => {
      for (let cur = start; cur; cur = cur.parentNode) {
        if (isBlockingDialog(cur)) return true;
      }
      return false;
    };
    if (checkAncestors(eventTarget)) return true;
    if (typeof document !== 'undefined') {
      if (checkAncestors(document.activeElement)) return true;
      const openDialogs = document.querySelectorAll?.('dialog[open]') ?? [];
      for (const dlg of openDialogs) {
        if (isBlockingDialog(dlg)) return true;
      }
    }
    return false;
  }

  _handleMaskKeyDown(event) {
    if (!this._maskOpen || !event) return;
    if (this._hasBlockingDialogAboveMask(event.target)) return;
    if (event.key === 'Escape') {
      if (this._maskEscapeHandled.has(event)) return;
      this._maskEscapeHandled.add(event);
      event.preventDefault?.();
      event.stopPropagation?.();
      event.stopImmediatePropagation?.();
      if (this._maskPendingExit) {
        this._dismissMaskUnsavedPrompt();
      } else {
        this.closeMaskEditor({restoreFocus: true});
      }
      return;
    }
    const histAction = historyShortcut(event);
    if (histAction) {
      if (this._maskShortcutHandled.has(event)) return;
      this._maskShortcutHandled.add(event);
      event.preventDefault?.();
      event.stopPropagation?.();
      event.stopImmediatePropagation?.();
      if (histAction === 'undo') this.undoMaskStroke();
      else if (histAction === 'redo') this.redoMaskStroke();
      return;
    }
    if (event.repeat && historyShortcut({
      ctrlKey: event.ctrlKey,
      metaKey: event.metaKey,
      altKey: event.altKey,
      shiftKey: event.shiftKey,
      key: event.key,
      target: event.target,
      isComposing: event.isComposing,
      repeat: false,
    })) {
      event.preventDefault?.();
      event.stopPropagation?.();
      event.stopImmediatePropagation?.();
    }
  }

  _attachMaskEscapeListener() {
    if (this._maskEscapeBound) return;
    this._maskEscapeBound = true;
    this._maskOverlayEl?.addEventListener?.('keydown', this._onMaskKeyDown);
    if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
      document.addEventListener('keydown', this._onMaskKeyDown, true);
    }
  }

  _detachMaskEscapeListener() {
    if (!this._maskEscapeBound) return;
    this._maskEscapeBound = false;
    this._maskOverlayEl?.removeEventListener?.('keydown', this._onMaskKeyDown);
    if (typeof document !== 'undefined' && typeof document.removeEventListener === 'function') {
      document.removeEventListener('keydown', this._onMaskKeyDown, true);
    }
  }

  _ensureMaskOverlay() {
    if (this._maskOverlayEl) return this._maskOverlayEl;
    const overlay = el('div', 'h3cp-mask-overlay');
    overlay.setAttribute('role', 'region');
    overlay.setAttribute('aria-label', 'Spatial mask editor overlay');

    const bar = el('div', 'h3cp-mask-overlay-bar');
    const primaryRow = el('div', 'h3cp-mask-bar-row h3cp-mask-bar-primary');
    const primaryLeft = el('div', 'h3cp-mask-bar-group');
    const tools = [
      ['brush', 'Brush'],
      ['eraser', 'Eraser'],
      ['rect', 'Rectangle'],
    ];
    this._maskOverlayToolButtons.clear();
    for (const [toolId, label] of tools) {
      const btn = button(label, `Use ${label.toLowerCase()} mask tool`, () => {
        this.setMaskTool(toolId);
        this._announceMask(`Selected ${label.toLowerCase()} tool.`);
      });
      btn.dataset.maskTool = toolId;
      btn.setAttribute('aria-pressed', String(this._maskTool === toolId));
      this._maskOverlayToolButtons.set(toolId, btn);
      primaryLeft.append(btn);
    }
    const sep = el('span', 'h3cp-mask-bar-sep');
    sep.setAttribute('aria-hidden', 'true');
    const undoBtn = button('Undo', 'Undo last mask stroke (Ctrl+Z)', () => this.undoMaskStroke());
    decorateIcon(undoBtn, 'undo', 'Undo', {text: true});
    undoBtn.title = 'Undo last mask stroke (Ctrl+Z)';
    undoBtn.dataset.maskAction = 'undo';
    undoBtn.disabled = true;
    this._maskUndoBtn = undoBtn;
    const redoBtn = button('Redo', 'Redo mask stroke (Ctrl+Shift+Z)', () => this.redoMaskStroke());
    decorateIcon(redoBtn, 'redo', 'Redo', {text: true});
    redoBtn.title = 'Redo mask stroke (Ctrl+Shift+Z)';
    redoBtn.dataset.maskAction = 'redo';
    redoBtn.disabled = true;
    this._maskRedoBtn = redoBtn;
    const clearBtn = button('Clear', 'Clear painted mask', () => {
      this.clearSpatialMask({commit: false});
      this._announceMask('Mask canvas cleared.');
    });
    clearBtn.dataset.maskAction = 'clear';
    this._maskOverlayClearBtn = clearBtn;
    primaryLeft.append(sep, undoBtn, redoBtn, clearBtn);

    const primaryRight = el('div', 'h3cp-mask-bar-end');
    const unsavedEl = el('span', 'h3cp-mask-unsaved', 'Unsaved changes');
    unsavedEl.hidden = !this._maskDirty;
    this._maskUnsavedEl = unsavedEl;
    const saveBtn = button('Save mask', 'Upload mask PNG and attach to this patch', () => this.saveSpatialMask(), 'h3ct-primary');
    this._maskSaveOverlayBtn = saveBtn;
    const doneBtn = button('Done', 'Close Stage mask editor overlay', () => this.closeMaskEditor({restoreFocus: true}));
    primaryRight.append(unsavedEl, saveBtn, doneBtn);
    primaryRow.append(primaryLeft, primaryRight);

    const rectRow = el('div', 'h3cp-mask-bar-row');
    const rectControls = el('div', 'h3cp-mask-rect-controls');
    rectControls.setAttribute('role', 'group');
    rectControls.setAttribute('aria-label', 'Numeric rectangle mask controls');
    const makeRectInput = (key, shortLabel, description, initialVal) => {
      const wrap = el('label', 'h3cp-mask-rect-field');
      const input = el('input', 'h3ct-number h3cp-mask-rect-num');
      Object.assign(input, {type: 'number', min: '0', max: '100', step: '1', value: String(initialVal)});
      input.dataset.maskRectField = key;
      input.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') {
          event.preventDefault();
          this.applyMaskRectPercent(
            this._maskRectInputs.x.value,
            this._maskRectInputs.y.value,
            this._maskRectInputs.w.value,
            this._maskRectInputs.h.value,
          );
        }
      });
      wrap.append(el('span', null, shortLabel), input);
      bindLabeledControl({label: wrap, control: input, description});
      return {wrap, input};
    };
    const xField = makeRectInput('x', 'X%', 'Rectangle X percent', 25);
    const yField = makeRectInput('y', 'Y%', 'Rectangle Y percent', 25);
    const wField = makeRectInput('w', 'W%', 'Rectangle width percent', 50);
    const hField = makeRectInput('h', 'H%', 'Rectangle height percent', 50);
    this._maskRectInputs = {x: xField.input, y: yField.input, w: wField.input, h: hField.input};
    const applyRectBtn = button('Apply rectangle', 'Add rectangle mask using X, Y, Width, and Height percentages', () => {
      this.applyMaskRectPercent(
        this._maskRectInputs.x.value,
        this._maskRectInputs.y.value,
        this._maskRectInputs.w.value,
        this._maskRectInputs.h.value,
      );
    });
    rectControls.append(xField.wrap, yField.wrap, wField.wrap, hField.wrap, applyRectBtn);

    const presetsWrap = el('div', 'h3cp-mask-presets');
    presetsWrap.setAttribute('role', 'group');
    presetsWrap.setAttribute('aria-label', 'Quick mask region presets');
    const presets = [
      ['Center', 25, 25, 50, 50],
      ['Left half', 0, 0, 50, 100],
      ['Right half', 50, 0, 50, 100],
      ['Full frame', 0, 0, 100, 100],
    ];
    for (const [label, xp, yp, wp, hp] of presets) {
      const presetBtn = button(label, `Apply ${label.toLowerCase()} mask preset`, () => {
        this.applyMaskRectPercent(xp, yp, wp, hp, label);
      });
      presetBtn.dataset.maskPreset = label.toLowerCase().replace(/\s+/g, '_');
      presetsWrap.append(presetBtn);
    }
    rectRow.append(rectControls, presetsWrap);

    const confirmStrip = el('div', 'h3cp-mask-confirm');
    confirmStrip.setAttribute('role', 'group');
    confirmStrip.setAttribute('aria-label', 'Unsaved mask changes');
    confirmStrip.hidden = true;
    const confirmText = el('span', 'h3cp-mask-confirm-text', 'Unsaved mask strokes.');
    const confirmActions = el('div', 'h3cp-mask-confirm-actions');
    const confirmSaveBtn = button(
      'Save and close',
      'Save mask PNG and continue closing',
      () => { void this._confirmMaskSaveAndClose(); },
      'h3ct-primary',
    );
    const confirmDiscardBtn = button(
      'Discard',
      'Discard unsaved mask strokes and close',
      () => this._confirmMaskDiscardAndClose(),
      'h3cp-mask-discard-btn',
    );
    const confirmKeepBtn = button(
      'Keep editing',
      'Stay in the mask editor and keep editing',
      () => this._dismissMaskUnsavedPrompt(),
    );
    confirmActions.append(confirmSaveBtn, confirmDiscardBtn, confirmKeepBtn);
    confirmStrip.append(confirmText, confirmActions);
    this._maskConfirmEl = confirmStrip;
    this._maskConfirmTextEl = confirmText;
    this._maskConfirmSaveBtn = confirmSaveBtn;
    this._maskConfirmDiscardBtn = confirmDiscardBtn;
    this._maskConfirmKeepBtn = confirmKeepBtn;

    bar.append(primaryRow, rectRow, confirmStrip);

    const descEl = el(
      'div',
      'h3cp-sr-only',
      'Use Arrow keys to move cursor, Shift plus Arrow keys for larger steps, Space to paint a dab, Enter to toggle continuous stroke painting, Ctrl+Z to undo a stroke, Ctrl+Shift+Z to redo, and Escape to close the mask editor.',
    );
    descEl.id = `h3cp-mask-desc-${this.instanceId}`;

    const liveEl = el('div', 'h3cp-sr-only');
    liveEl.setAttribute('role', 'status');
    liveEl.setAttribute('aria-live', 'polite');
    liveEl.setAttribute('aria-atomic', 'true');

    const canvas = el('canvas', 'h3cp-mask-canvas');
    const dims = this._maskCanvasDims();
    canvas.width = dims.width;
    canvas.height = dims.height;
    canvas.tabIndex = 0;
    canvas.setAttribute('tabindex', '0');
    canvas.setAttribute('role', 'application');
    canvas.setAttribute('aria-roledescription', 'interactive spatial mask canvas');
    canvas.setAttribute('aria-label', 'Spatial mask drawing canvas');
    canvas.setAttribute('aria-describedby', descEl.id);

    const reticle = el('canvas', 'h3cp-mask-reticle');
    reticle.width = dims.width;
    reticle.height = dims.height;
    reticle.setAttribute('aria-hidden', 'true');

    const pointOf = (event) => {
      const cw = canvas.width || 640;
      const ch = canvas.height || 360;
      const rect = typeof canvas.getBoundingClientRect === 'function'
        ? canvas.getBoundingClientRect()
        : {left: 0, top: 0, width: cw, height: ch};
      const inner = computeContainRect(rect, cw, ch);
      const rw = inner.width || cw;
      const rh = inner.height || ch;
      const cx = (Number(event.clientX) || 0) - inner.left;
      const cy = (Number(event.clientY) || 0) - inner.top;
      return {
        x: Math.max(0, Math.min(cw, (cx / rw) * cw)),
        y: Math.max(0, Math.min(ch, (cy / rh) * ch)),
      };
    };

    canvas.addEventListener('pointerdown', (event) => {
      event.preventDefault?.();
      canvas.setPointerCapture?.(event.pointerId);
      const pt = pointOf(event);
      this._maskDrawing = true;
      this._maskDragStart = pt;
      this._maskDragCurrent = pt;
      if (this._maskTool === 'brush' || this._maskTool === 'eraser') {
        this._pushMaskStroke({
          tool: this._maskTool,
          radius: Math.max(2, Number(this._maskBrushSize) || 28),
          points: [pt],
        });
        this._redrawMaskCanvas();
      }
    });

    canvas.addEventListener('pointermove', (event) => {
      if (!this._maskDrawing) return;
      const pt = pointOf(event);
      this._maskDragCurrent = pt;
      if (this._maskTool === 'brush' || this._maskTool === 'eraser') {
        const current = this._maskStrokes[this._maskStrokes.length - 1];
        if (current) {
          const wasDirty = this._maskDirty;
          if (this._maskSavedDepth === this._maskStrokes.length) {
            this._maskSavedDepth = -1;
          }
          current.points.push(pt);
          this._maskDirty = true;
          this._redrawMaskCanvas();
          if (!wasDirty) this._syncMaskToolbarState();
        }
      } else if (this._maskTool === 'rect') {
        this._redrawMaskCanvas(true);
      }
    });

    const finishPointer = (event) => {
      if (!this._maskDrawing) return;
      const pt = event ? pointOf(event) : this._maskDragCurrent;
      if (this._maskTool === 'rect' && this._maskDragStart && pt) {
        const x0 = Math.min(this._maskDragStart.x, pt.x);
        const y0 = Math.min(this._maskDragStart.y, pt.y);
        const w = Math.abs(pt.x - this._maskDragStart.x);
        const h = Math.abs(pt.y - this._maskDragStart.y);
        if (w >= 1 && h >= 1) {
          this._pushMaskStroke({tool: 'rect', x: x0, y: y0, w, h});
        }
      }
      this._maskDrawing = false;
      this._maskDragStart = null;
      this._maskDragCurrent = null;
      this._redrawMaskCanvas();
    };
    canvas.addEventListener('pointerup', finishPointer);
    canvas.addEventListener('pointercancel', finishPointer);

    canvas.addEventListener('focus', () => {
      this._maskCanvasFocused = true;
      const pt = this._ensureMaskCursor();
      this._redrawMaskReticle();
      this._announceMask(`Mask canvas focused. ${this._maskTool} tool at X ${pt.x}, Y ${pt.y}.`);
    });

    canvas.addEventListener('blur', () => {
      this._maskCanvasFocused = false;
      this._maskKeyStrokeActive = false;
      this._redrawMaskReticle();
    });

    canvas.addEventListener('keydown', (event) => {
      const key = event?.key;
      if (key === 'ArrowUp' || key === 'ArrowDown' || key === 'ArrowLeft' || key === 'ArrowRight') {
        event.preventDefault?.();
        event.stopPropagation?.();
        const step = event.shiftKey ? 32 : 8;
        const cur = this._ensureMaskCursor();
        const dx = key === 'ArrowLeft' ? -step : key === 'ArrowRight' ? step : 0;
        const dy = key === 'ArrowUp' ? -step : key === 'ArrowDown' ? step : 0;
        const next = {
          x: Math.max(0, Math.min(canvas.width, cur.x + dx)),
          y: Math.max(0, Math.min(canvas.height, cur.y + dy)),
        };
        this._maskCursor = next;
        if (this._maskKeyStrokeActive && (this._maskTool === 'brush' || this._maskTool === 'eraser')) {
          const current = this._maskStrokes[this._maskStrokes.length - 1];
          if (current && current.tool === this._maskTool && Array.isArray(current.points)) {
            if (this._maskSavedDepth === this._maskStrokes.length) {
              this._maskSavedDepth = -1;
            }
            current.points.push({...next});
            this._maskDirty = true;
            this._syncMaskToolbarState();
          } else {
            this._pushMaskStroke({
              tool: this._maskTool,
              radius: Math.max(2, Number(this._maskBrushSize) || 28),
              points: [{...next}],
            });
          }
          this._redrawMaskCanvas();
        }
        this._redrawMaskReticle();
        const suffix = this._maskKeyStrokeActive ? `, painting ${this._maskTool}` : '';
        this._announceMask(`Cursor at X ${next.x}, Y ${next.y}${suffix}.`);
      } else if (key === ' ' || key === 'Spacebar') {
        event.preventDefault?.();
        event.stopPropagation?.();
        this._paintMaskAtCursor({toggleContinuous: false});
      } else if (key === 'Enter') {
        event.preventDefault?.();
        event.stopPropagation?.();
        this._paintMaskAtCursor({toggleContinuous: true});
      }
    });

    const canvasWrap = el('div', 'h3cp-mask-canvas-wrap');
    canvasWrap.append(canvas, reticle);
    overlay.append(bar, canvasWrap, descEl, liveEl);
    this._maskOverlayEl = overlay;
    this._maskCanvasWrapEl = canvasWrap;
    this._maskCanvasEl = canvas;
    this._maskReticleCanvasEl = reticle;
    this._maskDescEl = descEl;
    this._maskLiveEl = liveEl;
    this._ensureMaskCursor();
    this._redrawMaskCanvas();
    this._redrawMaskReticle();
    return overlay;
  }

  _redrawMaskCanvas(withPreviewRect = false) {
    const canvas = this._maskCanvasEl;
    if (!canvas) return;
    const ctx2d = typeof canvas.getContext === 'function' ? canvas.getContext('2d') : null;
    if (!ctx2d) return;
    ctx2d.save?.();
    ctx2d.fillStyle = '#000000';
    ctx2d.fillRect?.(0, 0, canvas.width, canvas.height);
    const lastClearIdx = this._lastMaskClearIndex();
    if (lastClearIdx < 0 && this._maskBaseImage) {
      drawMaskWithAffineTransform(ctx2d, this._maskBaseImage, canvas.width, canvas.height, this._maskBaseTransform);
    }
    for (let idx = lastClearIdx + 1; idx < this._maskStrokes.length; idx += 1) {
      const stroke = this._maskStrokes[idx];
      if (!stroke || stroke.tool === 'clear') continue;
      if (stroke.tool === 'rect') {
        ctx2d.fillStyle = '#ffffff';
        ctx2d.fillRect?.(stroke.x, stroke.y, stroke.w, stroke.h);
      } else {
        const color = stroke.tool === 'eraser' ? '#000000' : '#ffffff';
        ctx2d.strokeStyle = color;
        ctx2d.fillStyle = color;
        ctx2d.lineWidth = stroke.radius * 2;
        ctx2d.lineCap = 'round';
        ctx2d.lineJoin = 'round';
        const pts = stroke.points ?? [];
        if (pts.length === 1) {
          ctx2d.beginPath?.();
          ctx2d.arc?.(pts[0].x, pts[0].y, stroke.radius, 0, Math.PI * 2);
          ctx2d.fill?.();
        } else if (pts.length > 1) {
          ctx2d.beginPath?.();
          ctx2d.moveTo?.(pts[0].x, pts[0].y);
          for (let i = 1; i < pts.length; i++) ctx2d.lineTo?.(pts[i].x, pts[i].y);
          ctx2d.stroke?.();
        }
      }
    }
    if (withPreviewRect && this._maskTool === 'rect' && this._maskDragStart && this._maskDragCurrent) {
      const x0 = Math.min(this._maskDragStart.x, this._maskDragCurrent.x);
      const y0 = Math.min(this._maskDragStart.y, this._maskDragCurrent.y);
      const w = Math.abs(this._maskDragCurrent.x - this._maskDragStart.x);
      const h = Math.abs(this._maskDragCurrent.y - this._maskDragStart.y);
      ctx2d.fillStyle = '#ffffff';
      ctx2d.fillRect?.(x0, y0, w, h);
    }
    ctx2d.restore?.();
  }

  _computeMaskBboxFromCanvas(canvas) {
    if (!canvas) return null;
    const width = canvas.width || 0;
    const height = canvas.height || 0;
    if (width <= 0 || height <= 0) return null;
    const ctx2d = typeof canvas.getContext === 'function' ? canvas.getContext('2d') : null;
    if (!ctx2d || typeof ctx2d.getImageData !== 'function') return null;
    let imgData;
    try {
      imgData = ctx2d.getImageData(0, 0, width, height);
    } catch {
      return null;
    }
    const data = imgData?.data;
    if (!data || data.length < width * height * 4) return null;
    let minX = width;
    let minY = height;
    let maxX = -1;
    let maxY = -1;
    for (let y = 0; y < height; y += 1) {
      const rowOffset = y * width * 4;
      for (let x = 0; x < width; x += 1) {
        const i = rowOffset + x * 4;
        if (data[i + 3] > 0 && (data[i] > 0 || data[i + 1] > 0 || data[i + 2] > 0)) {
          if (x < minX) minX = x;
          if (y < minY) minY = y;
          if (x > maxX) maxX = x;
          if (y > maxY) maxY = y;
        }
      }
    }
    if (maxX < minX || maxY < minY) return null;
    const x0 = Math.max(0, Math.min(1, minX / width));
    const y0 = Math.max(0, Math.min(1, minY / height));
    const x1 = Math.max(x0, Math.min(1, (maxX + 1) / width));
    const y1 = Math.max(y0, Math.min(1, (maxY + 1) / height));
    const bw = Math.max(1e-4, x1 - x0);
    const bh = Math.max(1e-4, y1 - y0);
    return [
      Number(x0.toFixed(4)),
      Number(y0.toFixed(4)),
      Number(Math.min(1 - x0, bw).toFixed(4)),
      Number(Math.min(1 - y0, bh).toFixed(4)),
    ];
  }

  _computeMaskBbox() {
    const canvas = this._maskCanvasEl;
    const pixelBbox = this._computeMaskBboxFromCanvas(canvas);
    if (pixelBbox) return pixelBbox;
    const width = canvas?.width || 640;
    const height = canvas?.height || 360;
    let minX = width;
    let minY = height;
    let maxX = 0;
    let maxY = 0;
    let any = false;
    const lastClearIdx = this._lastMaskClearIndex();
    if (lastClearIdx < 0 && Array.isArray(this._maskBaseBbox) && this._maskBaseBbox.length === 4) {
      const [bx, by, bw, bh] = this._maskBaseBbox;
      if (Number.isFinite(bx) && Number.isFinite(by) && Number.isFinite(bw) && Number.isFinite(bh) && bw > 0 && bh > 0) {
        minX = Math.min(minX, bx * width);
        minY = Math.min(minY, by * height);
        maxX = Math.max(maxX, (bx + bw) * width);
        maxY = Math.max(maxY, (by + bh) * height);
        any = true;
      }
    }
    for (let idx = lastClearIdx + 1; idx < this._maskStrokes.length; idx += 1) {
      const stroke = this._maskStrokes[idx];
      if (!stroke || stroke.tool === 'eraser' || stroke.tool === 'clear') continue;
      if (stroke.tool === 'rect') {
        minX = Math.min(minX, stroke.x);
        minY = Math.min(minY, stroke.y);
        maxX = Math.max(maxX, stroke.x + stroke.w);
        maxY = Math.max(maxY, stroke.y + stroke.h);
        any = true;
      } else if (stroke.tool === 'brush') {
        const r = Number(stroke.radius) || 12;
        for (const pt of stroke.points ?? []) {
          minX = Math.min(minX, pt.x - r);
          minY = Math.min(minY, pt.y - r);
          maxX = Math.max(maxX, pt.x + r);
          maxY = Math.max(maxY, pt.y + r);
          any = true;
        }
      }
    }
    if (!any) return null;
    const x0 = Math.max(0, Math.min(1, minX / width));
    const y0 = Math.max(0, Math.min(1, minY / height));
    const x1 = Math.max(x0, Math.min(1, maxX / width));
    const y1 = Math.max(y0, Math.min(1, maxY / height));
    const bw = Math.max(1e-4, x1 - x0);
    const bh = Math.max(1e-4, y1 - y0);
    return [
      Number(x0.toFixed(4)),
      Number(y0.toFixed(4)),
      Number(Math.min(1 - x0, bw).toFixed(4)),
      Number(Math.min(1 - y0, bh).toFixed(4)),
    ];
  }

  setMaskTool(tool) {
    if (!['brush', 'eraser', 'rect'].includes(tool)) return;
    this._maskTool = tool;
    this._maskKeyStrokeActive = false;
    for (const [id, btn] of this._maskToolButtons ?? []) {
      btn.setAttribute('aria-pressed', String(id === tool));
    }
    for (const [id, btn] of this._maskOverlayToolButtons) {
      btn.setAttribute('aria-pressed', String(id === tool));
    }
    this._redrawMaskReticle();
  }

  _boxMaskDims(editor) {
    const stageVideo = this.studio?.activeVideo?.() ?? this.studio?.stage?.querySelector?.('video:not(.h3cx-live)');
    const vw = Number(stageVideo?.videoWidth) || 0;
    const vh = Number(stageVideo?.videoHeight) || 0;
    const tlSize = editor?.host?.timelineSize?.() ?? this.studio?.host?.timelineSize?.();
    if (Array.isArray(tlSize) && Number(tlSize[0]) >= 16 && Number(tlSize[1]) >= 16) {
      return {width: Math.round(Number(tlSize[0])), height: Math.round(Number(tlSize[1]))};
    }
    const sw = Number(editor?.state?.settings?.width) || 0;
    const sh = Number(editor?.state?.settings?.height) || 0;
    if (sw >= 16 && sh >= 16) return {width: Math.round(sw), height: Math.round(sh)};
    if (vw >= 16 && vh >= 16) return {width: Math.round(vw), height: Math.round(vh)};
    return {width: 640, height: 360};
  }

  _visualBoxesOverlayConfig(ctx) {
    const reqBoxId = ctx.box.id;
    const reqPatchId = ctx.patch.id;
    return {
      owner: {kind: 'patch', boxId: reqBoxId, patchId: reqPatchId},
      boxId: reqBoxId,
      boxes: Array.isArray(ctx.patch.visual_boxes) ? structuredClone(ctx.patch.visual_boxes) : [],
      minFrame: ctx.patch.in_frame,
      maxFrame: ctx.patch.out_frame,
      readOnly: ctx.readOnly,
      forceBaseTake: true,
      onChange: (nextBoxes) => this._handleVisualBoxesChanged(reqBoxId, reqPatchId, nextBoxes),
      onClose: () => this._handleVisualBoxesClosed(reqBoxId, reqPatchId),
    };
  }

  openVisualBoxesOverlay() {
    const ctx = this._resolve();
    if (!ctx) return false;
    if (ctx.patch.kind !== 'ai_chunk' && ctx.patch.kind !== 'keyframe_chunk') return false;
    if (typeof this.studio?.openStageBoxOverlay !== 'function') return false;
    this._boxesOverlayOpen = true;
    this.studio.openStageBoxOverlay(this._visualBoxesOverlayConfig(ctx));
    this.render();
    return true;
  }

  closeVisualBoxesOverlay({rerender = true} = {}) {
    if (!this._boxesOverlayOpen) return false;
    this._boxesOverlayOpen = false;
    this.studio?.closeStageBoxOverlay?.();
    if (rerender && this.target) this.render();
    return true;
  }

  toggleVisualBoxesOverlay() {
    if (this._boxesOverlayOpen) return this.closeVisualBoxesOverlay();
    return this.openVisualBoxesOverlay();
  }

  _handleVisualBoxesChanged(boxId, patchId, nextBoxes) {
    const live = this._resolveTarget(boxId, patchId);
    if (!live || live.readOnly) return;
    const reqKey = `${boxId}:${patchId}`;
    const normalized = normalizeVisualBoxes(nextBoxes, {
      minFrame: live.patch.in_frame,
      maxFrame: live.patch.out_frame,
      strict: false,
    });
    const hasChange = normalized.some((b) => b.intent === 'change');
    const wasLocked = Boolean(live.patch.lock_to_boxes);
    const updates = {visual_boxes: normalized.length ? normalized : null};
    if (wasLocked && !hasChange) {
      updates.lock_to_boxes = false;
      updates.spatial_mask = null;
    }
    const updated = this._updateSpecific(boxId, patchId, updates);
    if (!updated) {
      if (this._boxesOverlayOpen && this.target?.boxId === boxId && this.target?.patchId === patchId) {
        this.studio?._stageAnnotations?.setBoxes?.(live.patch.visual_boxes ?? []);
      }
      return;
    }
    if (wasLocked) {
      if (hasChange) {
        this._boxMaskDirtyKeys.add(reqKey);
      } else {
        this._boxMaskDirtyKeys.delete(reqKey);
      }
    }
  }

  _handleVisualBoxesClosed(boxId, patchId) {
    this._boxesOverlayOpen = false;
    const reqKey = `${boxId}:${patchId}`;
    const live = this._resolveTarget(boxId, patchId);
    if (live && !live.readOnly && live.patch.lock_to_boxes && this._boxMaskDirtyKeys.has(reqKey)) {
      this.compileMaskFromBoxes(boxId, patchId);
      return;
    }
    if (this.target) this.render();
  }

  async compileMaskFromBoxes(boxId, patchId, {featherPx = null} = {}) {
    const live = this._resolveTarget(boxId, patchId);
    if (!live || live.readOnly || this._maskBusy) return null;
    if (live.patch.kind !== 'ai_chunk' && live.patch.kind !== 'keyframe_chunk') return null;
    const boxes = Array.isArray(live.patch.visual_boxes) ? structuredClone(live.patch.visual_boxes) : [];
    const hasChange = boxes.some((b) => b?.intent === 'change');
    const reqKey = `${boxId}:${patchId}`;
    if (!hasChange) {
      this._boxMaskDirtyKeys.delete(reqKey);
      this._maskNotes.set(reqKey, {text: 'Draw at least one red Change box to lock pixels.', problem: true});
      this.render();
      return null;
    }
    const rawFeather = featherPx != null ? Number(featherPx) : Number(this._boxFeatherPx);
    const reqFeatherPx = Number.isFinite(rawFeather)
      ? Math.max(0, Math.min(model.MAX_MASK_FEATHER_PX, rawFeather))
      : 16;
    const dims = this._boxMaskDims(live.editor);
    const payload = {
      visual_boxes: boxes,
      width: dims.width,
      height: dims.height,
      in_frame: live.patch.in_frame,
      out_frame: live.patch.out_frame,
      feather_px: reqFeatherPx,
      invert: false,
    };
    const ticket = ++this._boxMaskCompileTicket;
    this._maskBusy = true;
    this._maskNotes.set(reqKey, {text: 'Compiling region lock mask from Change boxes…', problem: false});
    this.render();
    try {
      let compiled;
      if (typeof live.editor.host?.compilePatchMaskFromBoxes === 'function') {
        compiled = await live.editor.host.compilePatchMaskFromBoxes(payload);
      } else if (typeof this.studio?.host?.compilePatchMaskFromBoxes === 'function') {
        compiled = await this.studio.host.compilePatchMaskFromBoxes(payload);
      } else if (typeof globalThis.fetch === 'function') {
        const resp = await globalThis.fetch('/h3c/patches/mask-from-boxes', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify(payload),
        });
        const data = await resp.json();
        if (!resp.ok || !data?.ok || !data.spatial_mask) {
          throw new Error(data?.error || 'Could not compile spatial mask from visual boxes.');
        }
        compiled = data.spatial_mask;
      } else {
        throw new Error('Region lock compilation is unavailable right now. Check that ComfyUI is running and try again.');
      }
      if (!compiled?.file?.filename) {
        throw new Error('Compiled box mask is missing file metadata.');
      }
      this._boxMaskDirtyKeys.delete(reqKey);
      this._updateSpecific(boxId, patchId, {
        spatial_mask: structuredClone(compiled),
        lock_to_boxes: true,
      });
      this._maskNotes.set(reqKey, {
        text: `Region locked outside Change boxes (${compiled.file.filename}).`,
        problem: false,
      });
      return compiled;
    } catch (error) {
      this._maskNotes.set(reqKey, {text: formatUserError(error, 'Could not compile region lock mask. Try again.'), problem: true});
      return null;
    } finally {
      if (ticket === this._boxMaskCompileTicket) this._maskBusy = false;
      this.render();
    }
  }

  async setLockToBoxes(enabled) {
    const ctx = this._resolve();
    if (!ctx || ctx.readOnly || this._maskBusy) return null;
    if (ctx.patch.kind !== 'ai_chunk' && ctx.patch.kind !== 'keyframe_chunk') return null;
    const reqKey = `${ctx.box.id}:${ctx.patch.id}`;
    if (enabled) {
      return this.compileMaskFromBoxes(ctx.box.id, ctx.patch.id);
    }
    const updated = this._update({spatial_mask: null, lock_to_boxes: false});
    if (!updated) return null;
    this._boxMaskDirtyKeys.delete(reqKey);
    this._maskNotes.set(reqKey, {text: 'Region lock disabled (visual boxes kept).', problem: false});
    this.render();
    return null;
  }

  clearVisualBoxes() {
    const ctx = this._resolve();
    if (!ctx || ctx.readOnly) return;
    const reqKey = `${ctx.box.id}:${ctx.patch.id}`;
    const updates = {visual_boxes: null};
    if (ctx.patch.lock_to_boxes) {
      updates.lock_to_boxes = false;
      updates.spatial_mask = null;
    }
    const updated = this._update(updates);
    if (!updated) return;
    this._boxMaskDirtyKeys.delete(reqKey);
    if (this._boxesOverlayOpen) {
      this.studio?._stageAnnotations?.setBoxes?.([]);
    }
  }

  _syncMaskSaveOverlayBtn() {
    const label = Number.isInteger(this._maskSaveTargetFrame)
      ? `Save mask (f${this._maskSaveTargetFrame})`
      : 'Save mask';
    if (this._maskSaveOverlayBtn) setText(this._maskSaveOverlayBtn, label);
    if (this.maskSaveBtn) setText(this.maskSaveBtn, label);
  }

  _snapshotMaskCanvas() {
    const src = this._maskCanvasEl;
    if (!src || !src.width || !src.height || typeof document === 'undefined') return null;
    const snap = document.createElement('canvas');
    snap.width = src.width;
    snap.height = src.height;
    const ctx2d = typeof snap.getContext === 'function' ? snap.getContext('2d') : null;
    if (!ctx2d || typeof ctx2d.drawImage !== 'function') return null;
    ctx2d.drawImage(src, 0, 0);
    return snap;
  }

  openMaskEditor({keyframeFrame = null} = {}) {
    const ctx = this._resolve();
    if (!ctx || ctx.readOnly) return;
    if (ctx.patch.kind !== 'ai_chunk' && ctx.patch.kind !== 'keyframe_chunk') return;
    this._maskOpen = true;
    this._maskSaveTargetFrame = Number.isInteger(keyframeFrame) ? keyframeFrame : null;
    if (this._boxesOverlayOpen) {
      this._boxesOverlayOpen = false;
      this.studio?.closeStageBoxOverlay?.();
    }
    this.studio?.setForceBaseTake?.(true);
    const existing = ctx.patch.spatial_mask;
    if (existing) {
      this._maskFeatherPx = Number(existing.feather_px ?? 0);
      this._maskDilationPx = Number(existing.dilation_px ?? 0);
      this._maskInvert = Boolean(existing.invert);
    }
    const overlay = this._ensureMaskOverlay();
    this._syncMaskSaveOverlayBtn();
    const dims = this._maskCanvasDims();
    if (this._maskCanvasEl && (this._maskCanvasEl.width !== dims.width || this._maskCanvasEl.height !== dims.height)) {
      this._maskCanvasEl.width = dims.width;
      this._maskCanvasEl.height = dims.height;
    }
    if (this._maskReticleCanvasEl && (this._maskReticleCanvasEl.width !== dims.width || this._maskReticleCanvasEl.height !== dims.height)) {
      this._maskReticleCanvasEl.width = dims.width;
      this._maskReticleCanvasEl.height = dims.height;
    }
    const mountTarget = this.studio?.stage ?? this.maskInlineHostEl;
    if (mountTarget && overlay.parentNode !== mountTarget) {
      mountTarget.append(overlay);
    }
    if (this.maskInlineHostEl) {
      this.maskInlineHostEl.hidden = mountTarget !== this.maskInlineHostEl;
    }
    this._alignMaskCanvasWrap();
    this._attachMaskVideoMetadataListener();
    this._ensureMaskCursor();
    this._loadExistingMaskBase(ctx, existing, {keyframeFrame: this._maskSaveTargetFrame});
    this._redrawMaskCanvas();
    this._redrawMaskReticle();
    this._syncMaskToolbarState();
    this.studio?.syncStageMaskPreview?.();
    this.render();
    this._attachMaskEscapeListener();
    this._maskFocusManager.activate({
      container: overlay,
      initialFocus: () => this._maskOverlayToolButtons.get(this._maskTool) ?? this._maskCanvasEl ?? overlay,
    });
  }

  closeMaskEditor({restoreFocus = true, keepBaseTake = false, force = false, discardDirty = false} = {}) {
    if (!force && this._maskOpen && this._maskDirty) {
      this._requestMaskExit({type: 'close', restoreFocus, keepBaseTake});
      return false;
    }
    this._clearMaskUnsavedPrompt();
    this._maskLoadTicket += 1;
    this._detachMaskEscapeListener();
    this._detachMaskVideoMetadataListener();
    this._detachMaskLayoutListeners();
    this._clearMaskCanvasWrapRect();
    this._maskSaveTargetFrame = null;
    this._syncMaskSaveOverlayBtn();
    if (!this._maskDirty || discardDirty) {
      this._maskStrokes = [];
      this._maskRedoStrokes = [];
      this._maskSavedDepth = 0;
      this._maskDirty = false;
      this._maskBaseImage = null;
      this._maskBaseFileKey = null;
      this._maskBaseBbox = null;
      this._maskBaseTransform = null;
    }
    if (!this._maskOpen && !this._maskOverlayEl?.parentNode) {
      this._maskFocusManager.deactivate({restoreFocus: false});
      if (!keepBaseTake && !this._boxesOverlayOpen) this.studio?.setForceBaseTake?.(false);
      this.studio?.syncStageMaskPreview?.();
      this._syncMaskToolbarState();
      return true;
    }
    this._maskOpen = false;
    this._maskDrawing = false;
    this._maskDragStart = null;
    this._maskDragCurrent = null;
    this._maskCanvasFocused = false;
    this._maskKeyStrokeActive = false;
    this._redrawMaskReticle();
    this._maskOverlayEl?.parentNode?.removeChild?.(this._maskOverlayEl);
    if (this.maskInlineHostEl) this.maskInlineHostEl.hidden = true;
    if (!keepBaseTake && !this._boxesOverlayOpen) this.studio?.setForceBaseTake?.(false);
    this.studio?.syncStageMaskPreview?.();
    if (this.target) this.render();
    this._syncMaskToolbarState();
    this._maskFocusManager.deactivate({restoreFocus});
    return true;
  }

  clearSpatialMask({commit = true} = {}) {
    const ctx = this._resolve();
    if (commit && ctx && !ctx.readOnly && (ctx.patch.spatial_mask != null || ctx.patch.lock_to_boxes)) {
      const updated = this._update({spatial_mask: null, lock_to_boxes: false});
      if (!updated) return;
      this._resetMaskCanvasState({resetParams: false});
      const reqKey = `${ctx.box.id}:${ctx.patch.id}`;
      this._boxMaskDirtyKeys.delete(reqKey);
      this._selectedMaskKeyframeFrames.delete(reqKey);
      this._maskSaveTargetFrame = null;
      this._syncMaskSaveOverlayBtn();
      this._maskNotes.set(reqKey, {text: 'Spatial mask cleared.', problem: false});
      this.render();
    } else if (!commit && this._maskOpen && this._hasVisibleMaskContent()) {
      const clearEntry = {
        tool: 'clear',
        prevBaseImage: this._maskBaseImage,
        prevBaseFileKey: this._maskBaseFileKey,
        prevBaseBbox: Array.isArray(this._maskBaseBbox) ? [...this._maskBaseBbox] : null,
        prevBaseTransform: this._maskBaseTransform ? {...this._maskBaseTransform} : null,
      };
      this._maskLoadTicket += 1;
      this._maskDrawing = false;
      this._maskDragStart = null;
      this._maskDragCurrent = null;
      this._maskKeyStrokeActive = false;
      this._maskBaseImage = null;
      this._maskBaseFileKey = null;
      this._maskBaseBbox = null;
      this._maskBaseTransform = null;
      this._pushMaskStroke(clearEntry);
      if (this._maskCanvasEl) this._redrawMaskCanvas();
      if (this._maskReticleCanvasEl) this._redrawMaskReticle();
      if (ctx) {
        const reqKey = `${ctx.box.id}:${ctx.patch.id}`;
        this._maskNotes.set(reqKey, {text: 'Mask canvas cleared.', problem: false});
        this.render();
      }
    } else {
      this._resetMaskCanvasState({resetParams: false});
      if (ctx) {
        const reqKey = `${ctx.box.id}:${ctx.patch.id}`;
        this._maskNotes.set(reqKey, {text: 'Mask canvas cleared.', problem: false});
        this.render();
      }
    }
  }

  async _exportMaskBlob() {
    const canvas = this._maskCanvasEl;
    if (canvas && typeof canvas.toBlob === 'function') {
      const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/png'));
      if (blob) return blob;
    }
    // Minimal valid 1x1 white PNG fallback for headless DOM environments without canvas.toBlob.
    const pngBytes = new Uint8Array([
      0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a,
      0x00, 0x00, 0x00, 0x0d, 0x49, 0x48, 0x44, 0x52,
      0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01,
      0x08, 0x00, 0x00, 0x00, 0x00, 0x3a, 0x7e, 0x9b, 0x55,
      0x00, 0x00, 0x00, 0x0a, 0x49, 0x44, 0x41, 0x54,
      0x78, 0x9c, 0x63, 0xf8, 0x0f, 0x00, 0x01, 0x01, 0x01, 0x00,
      0x18, 0xdd, 0x8d, 0xb4,
      0x00, 0x00, 0x00, 0x00, 0x49, 0x45, 0x4e, 0x44,
      0xae, 0x42, 0x60, 0x82,
    ]);
    return new Blob([pngBytes], {type: 'image/png'});
  }

  async uploadSpatialMaskFile(fileObj, {bbox = null, fromCanvas = false, keyframeFrame = null} = {}) {
    if (!fileObj) return null;
    const ctx = this._resolve();
    if (!ctx || ctx.readOnly || this._maskBusy) return null;
    if (ctx.patch.kind !== 'ai_chunk' && ctx.patch.kind !== 'keyframe_chunk') return null;
    const isKeyframeOverride = Number.isInteger(keyframeFrame);
    if (isKeyframeOverride && !ctx.patch.spatial_mask?.file) return null;
    const reqBoxId = ctx.box.id;
    const reqPatchId = ctx.patch.id;
    const reqKey = `${reqBoxId}:${reqPatchId}`;
    const reqFeatherPx = Math.max(0, Math.min(model.MAX_MASK_FEATHER_PX, Number(this._maskFeatherPx) || 0));
    const reqDilationPx = Math.max(0, Math.min(model.MAX_MASK_DILATION_PX, Number(this._maskDilationPx) || 0));
    const reqInvert = Boolean(this._maskInvert);
    const ticket = ++this._maskTicket;
    this._maskBusy = true;
    this._maskNotes.set(
      reqKey,
      {text: isKeyframeOverride ? `Saving mask override for f${keyframeFrame}…` : 'Saving spatial mask…', problem: false},
    );
    this.render();
    try {
      let uploaded;
      if (typeof ctx.editor.host?.uploadPatchMask === 'function') {
        uploaded = await ctx.editor.host.uploadPatchMask(fileObj);
      } else if (typeof globalThis.fetch === 'function') {
        const form = new FormData();
        form.append('mask', fileObj, fileObj.name || 'spatial_mask.png');
        const resp = await globalThis.fetch('/h3c/patches/mask-upload', {method: 'POST', body: form});
        const data = await resp.json();
        if (!resp.ok || !data?.ok || !data.file?.filename) {
          throw new Error(data?.error || 'Could not upload the spatial mask.');
        }
        uploaded = data.file;
      } else {
        throw new Error('Spatial mask upload is unavailable right now. Check that ComfyUI is running and try again.');
      }
      if (!uploaded?.filename) throw new Error('Uploaded spatial mask descriptor is missing filename.');
      const live = this._resolveTarget(reqBoxId, reqPatchId);
      let nextMask = null;
      if (live) {
        const existingMask = live.patch.spatial_mask;
        if (isKeyframeOverride) {
          if (!existingMask?.file) {
            throw new Error('Base spatial mask is required before setting a keyframe override.');
          }
          const nextKeyframes = maskKeyframesOf(live.patch);
          const kfEntry = nextKeyframes.find((kf) => kf.frame === keyframeFrame);
          if (!kfEntry) {
            throw new Error(`Mask keyframe f${keyframeFrame} no longer exists.`);
          }
          kfEntry.file = structuredClone(uploaded);
          if (fromCanvas) {
            kfEntry.tx = 0;
            kfEntry.ty = 0;
            kfEntry.sx = 1;
            kfEntry.sy = 1;
            kfEntry.rot_deg = 0;
          }
          nextMask = {
            ...structuredClone(existingMask),
            keyframes: nextKeyframes,
          };
        } else {
          const existingDilation = existingMask?.dilation_px;
          const nextDilation = existingDilation != null && Number.isFinite(Number(existingDilation))
            ? Math.max(0, Math.min(model.MAX_MASK_DILATION_PX, Number(existingDilation)))
            : (reqDilationPx > 0 ? reqDilationPx : undefined);
          const existingKeyframes = Array.isArray(existingMask?.keyframes) && existingMask.keyframes.length
            ? structuredClone(existingMask.keyframes)
            : undefined;
          nextMask = {
            file: structuredClone(uploaded),
            feather_px: reqFeatherPx,
            invert: reqInvert,
            ...(nextDilation !== undefined ? {dilation_px: nextDilation} : {}),
            ...(bbox ? {bbox} : {}),
            ...(existingKeyframes ? {keyframes: existingKeyframes} : {}),
          };
        }
        this._boxMaskDirtyKeys.delete(reqKey);
        this._updateSpecific(reqBoxId, reqPatchId, {spatial_mask: nextMask, lock_to_boxes: false});
      }
      if (this._targetKey() === reqKey) {
        this._maskDirty = false;
        this._clearMaskUnsavedPrompt();
        if (isKeyframeOverride && fromCanvas) {
          this._maskLoadTicket += 1;
          const snapshot = this._maskOpen ? this._snapshotMaskCanvas() : null;
          this._maskStrokes = [];
          this._maskRedoStrokes = [];
          this._maskSavedDepth = 0;
          this._maskBaseTransform = null;
          if (snapshot) {
            this._maskBaseImage = snapshot;
            this._maskBaseFileKey = this._maskFileKey(uploaded);
            this._redrawMaskCanvas();
          } else {
            this._maskBaseImage = null;
            this._maskBaseFileKey = null;
            if (this._maskOpen && live && nextMask) {
              this._loadExistingMaskBase(live, nextMask, {keyframeFrame});
              this._redrawMaskCanvas();
            }
          }
        } else if (!fromCanvas) {
          this._maskStrokes = [];
          this._maskRedoStrokes = [];
          this._maskSavedDepth = 0;
          this._maskBaseImage = null;
          this._maskBaseFileKey = null;
          if (!isKeyframeOverride) {
            this._maskBaseBbox = nextMask?.bbox ? [...nextMask.bbox] : null;
          }
          if (this._maskOpen && live && nextMask) {
            this._loadExistingMaskBase(live, nextMask, {keyframeFrame: isKeyframeOverride ? keyframeFrame : this._maskSaveTargetFrame});
            this._redrawMaskCanvas();
          }
        } else {
          this._maskSavedDepth = this._maskStrokes.length;
        }
        this._syncMaskToolbarState();
      }
      this._maskNotes.set(
        reqKey,
        {
          text: isKeyframeOverride
            ? `Saved mask override for f${keyframeFrame} (${uploaded.filename}).`
            : `Saved spatial mask (${uploaded.filename}).`,
          problem: false,
        },
      );
      return uploaded;
    } catch (error) {
      this._maskNotes.set(reqKey, {text: formatUserError(error, 'Could not save spatial mask. Try again.'), problem: true});
      return null;
    } finally {
      if (ticket === this._maskTicket) this._maskBusy = false;
      this.render();
    }
  }

  async saveSpatialMask() {
    const blob = await this._exportMaskBlob();
    const targetFrame = Number.isInteger(this._maskSaveTargetFrame) ? this._maskSaveTargetFrame : null;
    const bbox = targetFrame == null ? this._computeMaskBbox() : null;
    return this.uploadSpatialMaskFile(blob, {bbox, fromCanvas: true, keyframeFrame: targetFrame});
  }

  paintMaskKeyframe(frame = null, {force = false} = {}) {
    const ctx = this._resolve();
    if (!ctx || ctx.readOnly || this._maskBusy || !ctx.patch.spatial_mask) return null;
    const targetFrame = Number.isInteger(frame)
      ? frame
      : this._activeMaskKeyframe(ctx.box.id, ctx.patch)?.frame;
    if (!Number.isInteger(targetFrame)) return null;
    if (!force && this._maskOpen && this._maskDirty) {
      this._requestMaskExit({type: 'paintKeyframe', frame: targetFrame});
      return null;
    }
    const reqKey = `${ctx.box.id}:${ctx.patch.id}`;
    this._selectedMaskKeyframeFrames.set(reqKey, targetFrame);
    this._maskStrokes = [];
    this._maskRedoStrokes = [];
    this._maskSavedDepth = 0;
    this._maskDirty = false;
    this._clearMaskUnsavedPrompt();
    this.openMaskEditor({keyframeFrame: targetFrame});
    this.studio?.seekClipLocalFrame?.(ctx.box.id, targetFrame);
    return targetFrame;
  }

  async uploadMaskKeyframeFile(fileObj, frame = null) {
    if (!fileObj) return null;
    const ctx = this._resolve();
    if (!ctx || ctx.readOnly || this._maskBusy || !ctx.patch.spatial_mask) return null;
    const targetFrame = Number.isInteger(frame)
      ? frame
      : this._activeMaskKeyframe(ctx.box.id, ctx.patch)?.frame;
    if (!Number.isInteger(targetFrame)) return null;
    return this.uploadSpatialMaskFile(fileObj, {keyframeFrame: targetFrame});
  }

  clearMaskKeyframeFile(frame = null) {
    const ctx = this._resolve();
    if (!ctx || ctx.readOnly || this._maskBusy || !ctx.patch.spatial_mask) return null;
    const targetFrame = Number.isInteger(frame)
      ? frame
      : this._activeMaskKeyframe(ctx.box.id, ctx.patch)?.frame;
    if (!Number.isInteger(targetFrame)) return null;
    const nextKeyframes = maskKeyframesOf(ctx.patch);
    const entry = nextKeyframes.find((kf) => kf.frame === targetFrame);
    if (!entry || !entry.file) return null;
    const focusOrigin = captureFocusOrigin();
    delete entry.file;
    const reqKey = `${ctx.box.id}:${ctx.patch.id}`;
    this._maskNotes.set(reqKey, {text: `Cleared mask override for f${targetFrame}.`, problem: false});
    const updated = this._update({
      spatial_mask: {...ctx.patch.spatial_mask, keyframes: nextKeyframes},
    });
    if (this._maskOpen && Number.isInteger(this._maskSaveTargetFrame)) {
      const live = this._resolve();
      if (live?.patch?.spatial_mask) {
        this._maskBaseImage = null;
        this._maskBaseFileKey = null;
        this._loadExistingMaskBase(live, live.patch.spatial_mask, {keyframeFrame: this._maskSaveTargetFrame});
        this._redrawMaskCanvas();
      }
    }
    if (updated && focusOrigin === this.maskKfClearFileBtn && this.maskKfClearFileBtn.disabled) {
      restoreFocus(this.maskKfUploadBtn, this.maskKfPaintBtn);
    }
    return updated;
  }

  _activeMaskKeyframe(boxId, patch) {
    const keyframes = maskKeyframesOf(patch);
    const reqKey = `${boxId}:${patch.id}`;
    if (!keyframes.length) {
      this._selectedMaskKeyframeFrames.delete(reqKey);
      return null;
    }
    const selectedFrame = this._selectedMaskKeyframeFrames.get(reqKey);
    const matched = Number.isInteger(selectedFrame)
      ? keyframes.find((kf) => kf.frame === selectedFrame)
      : null;
    const active = matched ?? keyframes[0];
    this._selectedMaskKeyframeFrames.set(reqKey, active.frame);
    return active;
  }

  selectMaskKeyframe(frame, {force = false} = {}) {
    const ctx = this._resolve();
    if (!ctx || ctx.readOnly || this._maskBusy || !ctx.patch.spatial_mask) return null;
    const keyframes = maskKeyframesOf(ctx.patch);
    const matched = keyframes.find((kf) => kf.frame === frame);
    if (!matched) return null;
    if (
      !force
      && this._maskOpen
      && this._maskDirty
      && Number.isInteger(this._maskSaveTargetFrame)
      && this._maskSaveTargetFrame !== matched.frame
    ) {
      this._requestMaskExit({type: 'selectKeyframe', frame: matched.frame});
      return null;
    }
    const reqKey = `${ctx.box.id}:${ctx.patch.id}`;
    this._selectedMaskKeyframeFrames.set(reqKey, matched.frame);
    this._maskNotes.delete(reqKey);
    if (this._maskOpen && Number.isInteger(this._maskSaveTargetFrame)) {
      if (this._maskSaveTargetFrame !== matched.frame) {
        this._maskSaveTargetFrame = matched.frame;
        this._maskStrokes = [];
        this._maskRedoStrokes = [];
        this._maskSavedDepth = 0;
        this._maskDirty = false;
        this._clearMaskUnsavedPrompt();
        this._syncMaskSaveOverlayBtn();
        this._syncMaskToolbarState();
        this.studio?.seekClipLocalFrame?.(ctx.box.id, matched.frame);
      }
      this._loadExistingMaskBase(ctx, ctx.patch.spatial_mask, {keyframeFrame: matched.frame});
      this._redrawMaskCanvas();
    }
    this.studio?.syncStageMaskPreview?.();
    this.render();
    return matched;
  }

  _findMaskKeyframeChip(frame) {
    if (frame == null || !this.maskKfListEl?.childNodes) return null;
    const frameStr = String(frame);
    for (const chip of this.maskKfListEl.childNodes) {
      if (chip?.nodeType === 1 && chip.dataset?.maskKeyframeFrame === frameStr) return chip;
    }
    return null;
  }

  addMaskKeyframe(preferredFrame = null) {
    const ctx = this._resolve();
    if (!ctx || ctx.readOnly || this._maskBusy || !ctx.patch.spatial_mask) return null;
    const focusOrigin = captureFocusOrigin();
    const reqKey = `${ctx.box.id}:${ctx.patch.id}`;
    const playhead = preferredFrame != null ? preferredFrame : clipLocalPlayhead(this, ctx.editor, ctx.boxIndex);
    const nextFrame = nextAvailableMaskKeyframeFrame(ctx.patch, playhead);
    if (nextFrame == null) {
      this._maskNotes.set(reqKey, {text: 'Every frame in this patch already has a mask keyframe.', problem: true});
      this.render();
      if (focusOrigin === this.maskKfAddBtn && this.maskKfAddBtn.disabled) {
        const activeFrame = this._activeMaskKeyframe(ctx.box.id, ctx.patch)?.frame;
        restoreFocus(this._findMaskKeyframeChip(activeFrame), this.maskKfRemoveBtn);
      }
      return null;
    }
    const existingKfs = maskKeyframesOf(ctx.patch);
    let seed = {frame: nextFrame, tx: 0, ty: 0, sx: 1, sy: 1, rot_deg: 0};
    if (existingKfs.length) {
      const resolved = model.resolveSpatialMaskAtFrame(ctx.patch.spatial_mask, nextFrame);
      const rkf = resolved?.keyframes?.[0];
      if (rkf) {
        seed = {
          frame: nextFrame,
          tx: Number.isFinite(Number(rkf.tx)) ? Number(rkf.tx) : 0,
          ty: Number.isFinite(Number(rkf.ty)) ? Number(rkf.ty) : 0,
          sx: Number.isFinite(Number(rkf.sx)) && Number(rkf.sx) > 0 ? Number(rkf.sx) : 1,
          sy: Number.isFinite(Number(rkf.sy)) && Number(rkf.sy) > 0 ? Number(rkf.sy) : 1,
          rot_deg: Number.isFinite(Number(rkf.rot_deg)) ? Number(rkf.rot_deg) : 0,
        };
      }
    }
    const nextKeyframes = [...existingKfs, seed].sort((a, b) => a.frame - b.frame);
    this._selectedMaskKeyframeFrames.set(reqKey, nextFrame);
    this._maskNotes.delete(reqKey);
    const updated = this._update({
      spatial_mask: {...ctx.patch.spatial_mask, keyframes: nextKeyframes},
    });
    if (updated && focusOrigin === this.maskKfAddBtn && this.maskKfAddBtn.disabled) {
      restoreFocus(this._findMaskKeyframeChip(nextFrame), this.maskKfRemoveBtn);
    }
    return updated ? nextFrame : null;
  }

  removeMaskKeyframe(frame = null, {force = false} = {}) {
    const ctx = this._resolve();
    if (!ctx || ctx.readOnly || this._maskBusy || !ctx.patch.spatial_mask) return null;
    const keyframes = maskKeyframesOf(ctx.patch);
    if (!keyframes.length) return null;
    const focusOrigin = captureFocusOrigin();
    const reqKey = `${ctx.box.id}:${ctx.patch.id}`;
    const targetFrame = Number.isInteger(frame) ? frame : this._activeMaskKeyframe(ctx.box.id, ctx.patch)?.frame;
    const idx = keyframes.findIndex((kf) => kf.frame === targetFrame);
    if (idx < 0) return null;
    if (!force && this._maskOpen && this._maskDirty && this._maskSaveTargetFrame === targetFrame) {
      this._requestMaskExit({type: 'removeKeyframe', frame: targetFrame});
      return null;
    }
    const nextKeyframes = keyframes.filter((kf) => kf.frame !== targetFrame);
    this._maskNotes.delete(reqKey);
    let updated;
    if (!nextKeyframes.length) {
      this._selectedMaskKeyframeFrames.delete(reqKey);
      const nextMask = {...ctx.patch.spatial_mask};
      delete nextMask.keyframes;
      updated = this._update({spatial_mask: nextMask});
      if (this._maskOpen && this._maskSaveTargetFrame === targetFrame) {
        this._maskSaveTargetFrame = null;
        this._maskStrokes = [];
        this._maskRedoStrokes = [];
        this._maskSavedDepth = 0;
        this._maskDirty = false;
        this._clearMaskUnsavedPrompt();
        this._syncMaskSaveOverlayBtn();
        this._syncMaskToolbarState();
        const live = this._resolve();
        if (live?.patch?.spatial_mask) {
          this._maskBaseImage = null;
          this._maskBaseFileKey = null;
          this._loadExistingMaskBase(live, live.patch.spatial_mask, {keyframeFrame: null});
          this._redrawMaskCanvas();
        }
      }
    } else {
      const nextSelected = nextKeyframes[Math.min(idx, nextKeyframes.length - 1)].frame;
      this._selectedMaskKeyframeFrames.set(reqKey, nextSelected);
      updated = this._update({
        spatial_mask: {...ctx.patch.spatial_mask, keyframes: nextKeyframes},
      });
      if (this._maskOpen && this._maskSaveTargetFrame === targetFrame) {
        this._maskSaveTargetFrame = nextSelected;
        this._maskStrokes = [];
        this._maskRedoStrokes = [];
        this._maskSavedDepth = 0;
        this._maskDirty = false;
        this._clearMaskUnsavedPrompt();
        this._syncMaskSaveOverlayBtn();
        this._syncMaskToolbarState();
        this.studio?.seekClipLocalFrame?.(ctx.box.id, nextSelected);
        const live = this._resolve();
        if (live?.patch?.spatial_mask) {
          this._maskBaseImage = null;
          this._maskBaseFileKey = null;
          this._loadExistingMaskBase(live, live.patch.spatial_mask, {keyframeFrame: nextSelected});
          this._redrawMaskCanvas();
        }
      }
    }
    if (updated && focusOrigin === this.maskKfRemoveBtn && this.maskKfRemoveBtn.disabled) {
      restoreFocus(this.maskKfAddBtn);
    }
    return updated;
  }

  _updateMaskKeyframeField(field, rawValue, inputEl = null) {
    const ctx = this._resolve();
    if (!ctx || ctx.readOnly || this._maskBusy || !ctx.patch.spatial_mask) return null;
    const activeKf = this._activeMaskKeyframe(ctx.box.id, ctx.patch);
    if (!activeKf) return null;
    const reqKey = `${ctx.box.id}:${ctx.patch.id}`;
    const nextKeyframes = maskKeyframesOf(ctx.patch);
    const entry = nextKeyframes.find((kf) => kf.frame === activeKf.frame);
    if (!entry) return null;

    if (field === 'frame') {
      const lo = ctx.patch.in_frame;
      const hi = Math.max(lo, ctx.patch.out_frame - 1);
      const raw = String(rawValue ?? '').trim();
      const parsed = raw === '' ? NaN : Math.round(Number(raw));
      if (!Number.isFinite(parsed)) {
        if (inputEl) {
          inputEl.value = String(activeKf.frame);
          markCommittedNumberInput(inputEl);
        }
        return null;
      }
      const clamped = Math.max(lo, Math.min(hi, parsed));
      if (clamped !== activeKf.frame && nextKeyframes.some((kf) => kf.frame === clamped)) {
        if (inputEl) {
          inputEl.value = String(activeKf.frame);
          markCommittedNumberInput(inputEl);
        }
        this._maskNotes.set(reqKey, {text: `Mask keyframe already exists at frame f${clamped}.`, problem: true});
        this.render();
        return null;
      }
      entry.frame = clamped;
      nextKeyframes.sort((a, b) => a.frame - b.frame);
      if (inputEl) {
        inputEl.value = String(clamped);
        markCommittedNumberInput(inputEl);
      }
      this._selectedMaskKeyframeFrames.set(reqKey, clamped);
      this._maskNotes.delete(reqKey);
      const updated = this._update({
        spatial_mask: {...ctx.patch.spatial_mask, keyframes: nextKeyframes},
      });
      if (this._maskOpen && this._maskSaveTargetFrame === activeKf.frame) {
        this._maskSaveTargetFrame = clamped;
        this._syncMaskSaveOverlayBtn();
        this.studio?.seekClipLocalFrame?.(ctx.box.id, clamped);
        const live = this._resolve();
        if (live?.patch?.spatial_mask) {
          this._loadExistingMaskBase(live, live.patch.spatial_mask, {keyframeFrame: clamped});
          this._redrawMaskCanvas();
        }
      }
      return updated;
    }

    const raw = String(rawValue ?? '').trim();
    const parsed = raw === '' ? NaN : Number(raw);
    const positiveOnly = field === 'sx' || field === 'sy';
    if (!Number.isFinite(parsed) || (positiveOnly && parsed <= 0)) {
      if (inputEl) {
        inputEl.value = String(activeKf[field]);
        markCommittedNumberInput(inputEl);
      }
      if (positiveOnly) {
        const label = field === 'sx' ? 'Scale X' : 'Scale Y';
        this._maskNotes.set(reqKey, {text: `${label} must be greater than 0.`, problem: true});
        this.render();
      }
      return null;
    }
    entry[field] = parsed;
    if (inputEl) {
      inputEl.value = String(parsed);
      markCommittedNumberInput(inputEl);
    }
    this._maskNotes.delete(reqKey);
    const updated = this._update({
      spatial_mask: {...ctx.patch.spatial_mask, keyframes: nextKeyframes},
    });
    if (this._maskOpen && Number.isInteger(this._maskSaveTargetFrame)) {
      const live = this._resolve();
      if (live?.patch?.spatial_mask) {
        this._loadExistingMaskBase(live, live.patch.spatial_mask, {keyframeFrame: this._maskSaveTargetFrame});
        this._redrawMaskCanvas();
      }
    }
    return updated;
  }

  _syncTakesTabBadge() {
    const tab = this.tabButtons?.takes;
    if (!tab) return;
    const list = this.takesPanel?.list;
    const match = Boolean(
      this.target
      && list?.box === this.target.boxId
      && list?.patch === this.target.patchId
      && list.found?.ok !== false,
    );
    const section = match ? list.found?.patch : null;
    const count = section
      ? (section.in_use ? 1 : 0) + (Array.isArray(section.takes) ? section.takes.length : 0)
      : 0;
    setIconLabel(tab, count > 0 ? `Takes (${count})` : 'Takes');
    if (this.takesEmptyEl) {
      const hasVisiblePanel = Boolean(this.takesPanel?.patchSection && !this.takesPanel.patchSection.root.hidden);
      this.takesEmptyEl.hidden = !this.takesSlotEl || this.takesSlotEl.hidden || count > 0 || hasVisiblePanel;
    }
  }

  _buildDom() {
    // A. Crisp Header Bar: ← Clip N back button + right-aligned icon actions + clean human subtitle
    this.headerEl = el('div', 'h3cp-header');
    this.topbarEl = el('div', 'h3cp-topbar');
    this.backBtn = button('', 'Back to clip', () => {
      this.editor?.inspectClip?.();
    }, 'h3cp-back-btn');
    decorateIcon(this.backBtn, 'left', 'Clip 1', {text: true});

    this.actionsEl = el('div', 'h3cp-actions');
    this.bypassBtn = button('', 'Toggle patch bypass for A/B comparison against the base clip', () => {
      const ctx = this._resolve();
      if (!ctx || ctx.readOnly) return;
      if (typeof ctx.editor.togglePatchBypass === 'function') {
        ctx.editor.togglePatchBypass(ctx.box.id, ctx.patch.id);
      } else {
        ctx.editor.host?.undoStep?.();
        model.togglePatchBypass(ctx.editor.state, ctx.boxIndex, ctx.patch.id);
        ctx.editor.commit();
        ctx.editor.host?.undoStep?.();
      }
      this.render();
    }, 'h3cp-bypass-btn');
    decorateIcon(this.bypassBtn, 'eye', 'Bypass');
    this.bypassBtn.title = 'Toggle patch bypass for A/B comparison against the base clip';
    this.bypassBtn.setAttribute('aria-pressed', 'false');
    this._bypassIconState = false;

    this.promoteBtn = button('', 'Promote this rendered/take patch into a standalone clip on the timeline', () => {
      const ctx = this._resolve();
      if (!ctx || ctx.readOnly) return;
      try {
        if (typeof ctx.editor.promotePatch === 'function') {
          ctx.editor.promotePatch(ctx.box.id, ctx.patch.id);
        } else {
          const baseCreated = ctx.editor.activeTakeCreatedFor?.(ctx.boxIndex) ?? null;
          const patchMap = ctx.editor.patchCreatedMapFor?.(ctx.boxIndex) ?? null;
          const patchCreated = patchMap?.[ctx.patch.id] ?? ctx.patchStatus?.created ?? null;
          ctx.editor.host?.undoStep?.();
          const res = model.promotePatchToClip(ctx.editor.state, ctx.boxIndex, ctx.patch.id, baseCreated, patchCreated, patchMap);
          ctx.editor.selected = res.promotedIndex;
          ctx.editor.commit();
          ctx.editor.host?.undoStep?.();
          ctx.editor.inspectClip?.();
        }
      } catch (error) {
        this.note = {text: formatUserError(error, 'Could not promote patch. Try again.'), problem: true};
        this.render();
      }
    }, 'h3cp-promote-btn');
    decorateIcon(this.promoteBtn, 'promote', 'Promote to Clip');

    this.deleteBtn = button('', 'Remove this patch from the clip', () => {
      const ctx = this._resolve();
      if (!ctx || ctx.readOnly) return;
      if (typeof ctx.editor.removePatch === 'function') {
        ctx.editor.removePatch(ctx.box.id, ctx.patch.id);
      } else {
        ctx.editor.host?.undoStep?.();
        model.removePatch(ctx.editor.state, ctx.boxIndex, ctx.patch.id);
        ctx.editor.commit();
        ctx.editor.host?.undoStep?.();
        ctx.editor.inspectClip?.();
      }
    }, 'h3cp-delete-btn');
    decorateIcon(this.deleteBtn, 'trash', 'Delete Patch');
    this.deleteBtn.title = 'Remove this patch from the clip';

    this.actionsEl.append(this.bypassBtn, this.promoteBtn, this.deleteBtn);
    this.topbarEl.append(this.backBtn, this.actionsEl);

    this.headEl = el('div', 'h3cp-head');
    this.rangeEl = el('span', 'h3cp-range');
    this.headEl.append(this.rangeEl);
    this.headerEl.append(this.topbarEl, this.headEl);

    // Stale base_take banner + one-click CTA (right below header when applicable)
    this.staleBannerEl = el('div', 'h3cp-stale-banner');
    this.staleBannerEl.setAttribute('role', 'alert');
    this.staleBannerEl.hidden = true;
    this.staleTextEl = el('p', null,
      'The base clip changed since this patch was rendered. Playback skips this patch until you re-render it.');
    this.staleRerenderBtn = button(
      'Re-render patch on new take',
      'Queue a new render of this patch against the clip’s current base take',
      () => this.renderChunk(),
      'h3ct-primary',
    );
    this.staleBannerEl.append(this.staleTextEl, this.staleRerenderBtn);

    // B. Iconic Patch Type Segmented Control
    this.modeSwitcherEl = el('div', 'h3cp-mode-switcher');
    this.modeSwitcherEl.setAttribute('role', 'group');
    this.modeSwitcherEl.setAttribute('aria-label', 'Patch mode');
    this.modeSwitcherEl.hidden = true;

    // C. Classic Studio Underline Sub-Tabs (Edit | Settings | Takes)
    this.tabsEl = el('div', 'h3ct-panel-tabs h3cp-tabs');
    this.tabsEl.setAttribute('role', 'tablist');
    this.tabsEl.setAttribute('aria-label', 'Patch inspector sections');
    this.tabButtons = {};
    this.tabPanels = {};
    for (const [key, iconName, label] of TABS) {
      const tab = button('', '', () => this.setTab(key));
      tab.setAttribute('role', 'tab');
      tab.id = `h3cp-tab-${key}-${this.instanceId}`;
      decorateIcon(tab, iconName, label, {text: true});
      const panel = el('div', 'h3ct-tabpanel h3cp-tabpanel');
      panel.setAttribute('role', 'tabpanel');
      panel.id = `h3cp-panel-${key}-${this.instanceId}`;
      panel.setAttribute('aria-labelledby', tab.id);
      tab.setAttribute('aria-controls', panel.id);
      tab.addEventListener('keydown', (event) => {
        if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
        const visibleKeys = TABS.map(([k]) => k).filter((k) => !this.tabButtons[k].hidden);
        if (!visibleKeys.length) return;
        event.preventDefault();
        const at = visibleKeys.indexOf(key);
        const nextKey = event.key === 'Home' ? visibleKeys[0]
          : event.key === 'End' ? visibleKeys[visibleKeys.length - 1]
          : visibleKeys[(at + (event.key === 'ArrowRight' ? 1 : visibleKeys.length - 1)) % visibleKeys.length];
        this.setTab(nextKey);
        this.tabButtons[nextKey].focus?.();
      });
      this.tabButtons[key] = tab;
      this.tabPanels[key] = panel;
      this.tabsEl.append(tab);
    }

    // --- Tab 1: Edit ---
    // Kind-specific custom section slot (Promoted Take card, Fix frame Step 1 card)
    this.kindSectionEl = el('div', 'h3cp-section h3cp-kind-section');
    this.kindSectionEl.hidden = true;

    // Audio action slot on Edit tab (mounts this.audioBlockEl when patch.kind === 'audio_patch')
    this.editAudioSlotEl = el('div', 'h3cp-section h3cp-edit-audio-slot');
    this.editAudioSlotEl.hidden = true;

    // Prompt + collapsible reference chips + AI Assist
    this.promptWrapEl = el('div', 'h3cp-group');
    this.promptEl = el('textarea', 'h3ct-text h3cp-prompt');
    this.promptEl.rows = 4;
    this.promptEl.placeholder = 'Describe what to change in this part of the clip…';
    this.promptEl.addEventListener('input', () => {
      this._update({prompt: this.promptEl.value}, {typing: true});
    });
    this.promptEl.addEventListener('change', () => {
      this._update({prompt: this.promptEl.value}, {typing: false});
    });

    const promptField = el('label', 'h3cp-field');
    this.promptLabelEl = el('span', 'h3cp-group-title', 'What should change?');
    promptField.append(this.promptLabelEl, this.promptEl);
    bindLabeledControl({label: promptField, control: this.promptEl, description: 'Patch prompt'});

    this.refsDetailsEl = el('details', 'h3cp-refs-details');
    this.refsSummaryEl = el('summary', 'h3cp-refs-summary', 'Insert reference');
    this.chipsEl = el('div', 'h3cp-chips');
    this.refsDetailsEl.append(this.refsSummaryEl, this.chipsEl);

    this.aiAssistEl = el('div', 'h3cp-ai-assist');
    const aiHead = el('div', 'h3cp-ai-head');
    const aiTitle = el('span', 'h3cp-ai-title');
    aiTitle.append(icon('sparkles'), 'AI Assist');
    const visionField = el('label', 'h3cp-vision-field');
    this.mediaModeSelect = el('select', 'h3ct-select h3cp-select-compact');
    for (const [value, label] of CHUNK_MEDIA_MODES) this.mediaModeSelect.append(option(value, label));
    this.mediaModeSelect.value = this.mediaMode;
    this.mediaModeSelect.addEventListener('change', () => {
      this.mediaMode = this.mediaModeSelect.value;
      this._mediaModeUserSet = true;
      this.lastMediaRoute = null;
      if (this.target) this._patchMediaRoutes.delete(`${this.target.boxId}:${this.target.patchId}`);
      setText(this.mediaRouteEl, formatMediaRouteCaption(this._effectiveMediaRoute(), this.mediaMode));
    });
    visionField.append(el('span', null, 'Vision input'), this.mediaModeSelect);
    bindLabeledControl({label: visionField, control: this.mediaModeSelect, description: 'Chunk media mode'});
    aiHead.append(aiTitle, visionField);

    this.mediaRouteEl = el('p', 'h3cp-media-route', formatMediaRouteCaption(null, this.mediaMode));
    this.aiHistoryEl = el('div', 'h3cp-ai-history');
    this.aiHistoryEl.hidden = true;
    const aiRow = el('div', 'h3cp-ai-row');
    this.aiInput = el('input', 'h3ct-input h3cp-ai-input');
    this.aiInput.type = 'text';
    this.aiInput.setAttribute('aria-label', 'AI Assist instruction');
    this.aiInput.placeholder = 'Describe what to fix…';
    this.aiInput.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' && !event.shiftKey) {
        event.preventDefault();
        this.askAi();
      }
    });
    this.aiAskBtn = button('Ask AI', 'Draft or refine the prompt and patch settings (never auto-queues GPU)', () => this.askAi(), 'h3ct-primary h3cp-ai-ask');
    this.aiClearBtn = button('', 'Clear AI Assist conversation history for this patch', () => {
      this._update({ai_history: []});
      setText(this.aiNoteEl, '');
      this.aiNoteEl.hidden = true;
    }, 'h3cp-ai-clear');
    decorateIcon(this.aiClearBtn, 'close', 'Clear chat');
    this.aiClearBtn.title = 'Clear AI Assist conversation history for this patch';
    this.aiClearBtn.hidden = true;
    aiRow.append(this.aiInput, this.aiAskBtn, this.aiClearBtn);

    this.aiNoteEl = el('p', 'h3cp-note');
    this.aiNoteEl.setAttribute('role', 'status');
    this.aiNoteEl.hidden = true;
    this.aiAssistEl.append(aiHead, this.mediaRouteEl, this.aiHistoryEl, aiRow, this.aiNoteEl);

    this.promptWrapEl.append(promptField, this.refsDetailsEl, this.aiAssistEl);

    // Unified Visual boxes & region lock card (for ai_chunk and keyframe_chunk)
    this.maskCardEl = el('div', 'h3cp-card h3cp-mask-card');
    this.maskCardEl.hidden = true;
    const boxesHead = el('div', 'h3cp-mask-head');
    boxesHead.append(el('p', 'h3cp-group-title', 'Visual boxes & region lock'));
    const boxesActions = el('div', 'h3cp-boxes-actions');
    this.visualBoxesToggleBtn = button(
      'Draw boxes on Stage',
      'Draw numbered Change/Keep bounding boxes over the clip on Stage',
      () => this.toggleVisualBoxesOverlay(),
    );
    this.visualBoxesToggleBtn.setAttribute('aria-pressed', 'false');
    this.visualBoxesBadgeEl = el('span', 'h3cp-boxes-badge', '');
    this.visualBoxesBadgeEl.hidden = true;
    this.visualBoxesClearBtn = button('Clear boxes', 'Remove all visual boxes from this patch', () => this.clearVisualBoxes());
    this.visualBoxesClearBtn.hidden = true;
    boxesActions.append(this.visualBoxesToggleBtn, this.visualBoxesBadgeEl, this.visualBoxesClearBtn);
    boxesHead.append(boxesActions);

    this.visualBoxesChipsEl = el('div', 'h3cp-boxes-chips');
    this.visualBoxesChipsEl.hidden = true;

    this.lockToBoxesRowEl = el('div', 'h3cp-lock-row');
    const lockLabel = el('label', 'h3cp-field-inline h3c-checkbox-target');
    this.lockToBoxesInput = el('input');
    this.lockToBoxesInput.type = 'checkbox';
    this.lockToBoxesInput.setAttribute('aria-label', 'Lock pixels outside Change boxes');
    this.lockToBoxesInput.addEventListener('change', () => {
      this.setLockToBoxes(Boolean(this.lockToBoxesInput.checked));
    });
    lockLabel.append(this.lockToBoxesInput, el('span', 'h3cp-label', 'Lock pixels outside Change boxes'));

    const boxFeatherWrap = el('label', 'h3cp-fade-item');
    this.boxFeatherInput = el('input', 'h3ct-number h3cp-num');
    Object.assign(this.boxFeatherInput, {
      type: 'number',
      min: '0',
      max: String(model.MAX_MASK_FEATHER_PX),
      step: '1',
      value: String(this._boxFeatherPx),
    });
    this.boxFeatherInput.addEventListener('change', () => {
      const parsed = Number(this.boxFeatherInput.value);
      const val = Number.isFinite(parsed) ? Math.max(0, Math.min(model.MAX_MASK_FEATHER_PX, parsed)) : 16;
      this._boxFeatherPx = val;
      this.boxFeatherInput.value = String(val);
      const cur = this._resolve();
      if (cur && !cur.readOnly && cur.patch.lock_to_boxes) {
        this.compileMaskFromBoxes(cur.box.id, cur.patch.id, {featherPx: val});
      }
    });
    boxFeatherWrap.append(el('span', 'h3cp-label', 'Feather px'), this.boxFeatherInput);
    bindLabeledControl({label: boxFeatherWrap, control: this.boxFeatherInput, description: 'Region lock feather radius in pixels'});
    this.lockToBoxesRowEl.append(lockLabel, boxFeatherWrap);

    this.lockChunkTipEl = el(
      'p',
      'h3cp-lock-tip',
      "Tip: For object removal, enable 'Allow major motion or lip-sync changes' in Settings so @chunk doesn't re-draw the removed object.",
    );
    this.lockChunkTipEl.hidden = true;

    this.advancedMaskDetailsEl = el('details', 'h3cp-adv-mask-details');
    this.advancedMaskSummaryEl = el('summary', null, 'Advanced brush mask');
    const advMaskBody = el('div', 'h3cp-adv-mask-body');
    const maskHead = el('div', 'h3cp-mask-head');
    this.maskToggleBtn = button('Edit brush mask on Stage', 'Open the Stage brush mask drawing overlay', () => {
      if (this._maskOpen) this.closeMaskEditor();
      else this.openMaskEditor();
    });
    maskHead.append(this.maskToggleBtn);

    const maskToolsRow = el('div', 'h3cp-mask-tools');
    maskToolsRow.setAttribute('role', 'group');
    maskToolsRow.setAttribute('aria-label', 'Spatial mask tools');
    this._maskToolButtons = new Map();
    for (const [toolId, label] of [['brush', 'Brush'], ['eraser', 'Eraser'], ['rect', 'Rectangle']]) {
      const tBtn = button(label, `Select ${label.toLowerCase()} mask tool`, () => this.setMaskTool(toolId));
      tBtn.dataset.maskTool = toolId;
      tBtn.setAttribute('aria-pressed', String(this._maskTool === toolId));
      this._maskToolButtons.set(toolId, tBtn);
      maskToolsRow.append(tBtn);
    }

    const maskParamsRow = el('div', 'h3cp-mask-row');
    const brushWrap = el('label', 'h3cp-fade-item');
    this.maskBrushInput = el('input', 'h3ct-number h3cp-num');
    Object.assign(this.maskBrushInput, {type: 'number', min: '2', max: '160', step: '2', value: String(this._maskBrushSize)});
    this.maskBrushInput.addEventListener('change', () => {
      const val = Math.max(2, Math.min(160, Math.round(Number(this.maskBrushInput.value) || 28)));
      this._maskBrushSize = val;
      this.maskBrushInput.value = String(val);
    });
    brushWrap.append(el('span', 'h3cp-label', 'Brush px'), this.maskBrushInput);
    bindLabeledControl({label: brushWrap, control: this.maskBrushInput, description: 'Mask brush size'});

    const featherWrap = el('label', 'h3cp-fade-item');
    this.maskFeatherInput = el('input', 'h3ct-number h3cp-num');
    Object.assign(this.maskFeatherInput, {
      type: 'number',
      min: '0',
      max: String(model.MAX_MASK_FEATHER_PX),
      step: '1',
      value: String(this._maskFeatherPx),
    });
    this.maskFeatherInput.addEventListener('change', () => {
      const val = Math.max(0, Math.min(model.MAX_MASK_FEATHER_PX, Number(this.maskFeatherInput.value) || 0));
      this._maskFeatherPx = val;
      this.maskFeatherInput.value = String(val);
      const cur = this._resolve();
      if (cur && !cur.readOnly && cur.patch.spatial_mask) {
        this._update({spatial_mask: {...cur.patch.spatial_mask, feather_px: val}});
      }
    });
    featherWrap.append(el('span', 'h3cp-label', 'Feather px'), this.maskFeatherInput);
    bindLabeledControl({label: featherWrap, control: this.maskFeatherInput, description: 'Mask feather radius in pixels'});

    const dilationWrap = el('label', 'h3cp-fade-item');
    this.maskDilationInput = el('input', 'h3ct-number h3cp-num');
    Object.assign(this.maskDilationInput, {
      type: 'number',
      min: '0',
      max: String(model.MAX_MASK_DILATION_PX),
      step: '1',
      value: String(this._maskDilationPx),
    });
    markCommittedNumberInput(this.maskDilationInput);
    this.maskDilationInput.addEventListener('change', () => {
      const parsed = Number(this.maskDilationInput.value);
      const val = Number.isFinite(parsed) ? Math.max(0, Math.min(model.MAX_MASK_DILATION_PX, parsed)) : 0;
      this._maskDilationPx = val;
      this.maskDilationInput.value = String(val);
      markCommittedNumberInput(this.maskDilationInput);
      const cur = this._resolve();
      if (cur && !cur.readOnly && !this._maskBusy && cur.patch.spatial_mask) {
        this._maskNotes.delete(`${cur.box.id}:${cur.patch.id}`);
        this._update({spatial_mask: {...cur.patch.spatial_mask, dilation_px: val}});
      }
    });
    dilationWrap.append(el('span', 'h3cp-label', 'Dilation px'), this.maskDilationInput);
    setAccessibleLabel(this.maskDilationInput, {description: 'Mask dilation radius in pixels'});

    const invertWrap = el('label', 'h3cp-field-inline h3c-checkbox-target');
    this.maskInvertInput = el('input');
    this.maskInvertInput.type = 'checkbox';
    this.maskInvertInput.setAttribute('aria-label', 'Invert spatial mask');
    this.maskInvertInput.addEventListener('change', () => {
      this._maskInvert = Boolean(this.maskInvertInput.checked);
      const cur = this._resolve();
      if (cur && !cur.readOnly && cur.patch.spatial_mask) {
        this._update({spatial_mask: {...cur.patch.spatial_mask, invert: this._maskInvert}});
      }
    });
    invertWrap.append(this.maskInvertInput, el('span', 'h3cp-label', 'Invert'));
    maskParamsRow.append(brushWrap, featherWrap, dilationWrap, invertWrap);

    this.maskInlineHostEl = el('div', 'h3cp-mask-inline-host');
    this.maskInlineHostEl.hidden = true;

    const maskActionsRow = el('div', 'h3cp-mask-actions');
    this.maskSaveBtn = button('Save mask', 'Save painted mask as grayscale PNG', () => this.saveSpatialMask(), 'h3ct-primary');
    this.maskFileInput = el('input', 'h3cp-kf-file');
    this.maskFileInput.type = 'file';
    this.maskFileInput.accept = 'image/png,image/*';
    this.maskFileInput.hidden = true;
    this.maskFileInput.setAttribute('aria-label', 'Upload spatial mask PNG');
    this.maskFileInput.addEventListener('change', () => {
      const chosen = this.maskFileInput.files?.[0];
      if (chosen) this.uploadSpatialMaskFile(chosen);
      this.maskFileInput.value = '';
    });
    this.maskUploadBtn = button('Upload mask', 'Upload a grayscale PNG mask file', () => this.maskFileInput.click());
    this.maskClearBtn = button('Clear mask', 'Clear spatial mask from this patch', () => this.clearSpatialMask({commit: true}));
    maskActionsRow.append(this.maskSaveBtn, this.maskUploadBtn, this.maskClearBtn, this.maskFileInput);

    // Inline Mask keyframes subsection (reuses anchor-chip strip pattern from keyframe_chunk)
    this.maskKeyframesEl = el('div', 'h3cp-mask-kf');
    const maskKfHead = el('div', 'h3cp-mask-kf-head');
    maskKfHead.append(el('p', 'h3cp-mask-kf-title', 'Mask keyframes'));
    const maskKfControls = el('div', 'h3cp-kf-anchor-controls');
    this.maskKfAddBtn = button('+ Add keyframe', 'Add an affine mask keyframe at the current playhead frame', () => {
      this.addMaskKeyframe();
    });
    this.maskKfRemoveBtn = button('Remove', 'Remove the selected mask keyframe', () => {
      this.removeMaskKeyframe();
    });
    maskKfControls.append(this.maskKfAddBtn, this.maskKfRemoveBtn);
    maskKfHead.append(maskKfControls);

    this.maskKfListEl = el('div', 'h3cp-kf-anchor-list');
    this.maskKfListEl.setAttribute('role', 'group');
    this.maskKfListEl.setAttribute('aria-label', 'Mask keyframes');

    this.maskKfEditorEl = el('div', 'h3cp-mask-kf-editor');
    this.maskKfEditorEl.hidden = true;
    this.maskKfFileRowEl = el('div', 'h3cp-mask-kf-file-row');
    this.maskKfFileBadgeEl = el('span', 'h3cp-mask-kf-file-badge');
    this.maskKfFileBadgeEl.hidden = true;
    this.maskKfFileInput = el('input', 'h3cp-kf-file');
    this.maskKfFileInput.type = 'file';
    this.maskKfFileInput.accept = 'image/png,image/*';
    this.maskKfFileInput.hidden = true;
    this.maskKfFileInput.setAttribute('aria-label', 'Upload keyframe spatial mask override PNG');
    this.maskKfFileInput.addEventListener('change', () => {
      const chosen = this.maskKfFileInput.files?.[0];
      if (chosen) this.uploadMaskKeyframeFile(chosen);
      this.maskKfFileInput.value = '';
    });
    this.maskKfPaintBtn = button('Paint', 'Paint a custom mask override for this keyframe on Stage', () => {
      this.paintMaskKeyframe();
    });
    this.maskKfPaintBtn.setAttribute('aria-label', 'Paint mask override for selected keyframe');
    this.maskKfUploadBtn = button('Upload', 'Upload a custom mask PNG override for this keyframe', () => {
      this.maskKfFileInput.click();
    });
    this.maskKfUploadBtn.setAttribute('aria-label', 'Upload mask override PNG for selected keyframe');
    this.maskKfClearFileBtn = button('Clear', 'Clear this keyframe mask override and inherit the base mask', () => {
      this.clearMaskKeyframeFile();
    });
    this.maskKfClearFileBtn.setAttribute('aria-label', 'Clear mask override for selected keyframe');
    this.maskKfFileActionsEl = el('div', 'h3cp-mask-kf-file-actions');
    this.maskKfFileActionsEl.setAttribute('role', 'group');
    this.maskKfFileActionsEl.setAttribute('aria-label', 'Keyframe mask override actions');
    this.maskKfFileActionsEl.append(
      this.maskKfPaintBtn,
      this.maskKfUploadBtn,
      this.maskKfClearFileBtn,
      this.maskKfFileInput,
    );
    this.maskKfFileRowEl.append(this.maskKfFileBadgeEl, this.maskKfFileActionsEl);

    const makeMaskKfNumInput = (field, labelText, description, attrs) => {
      const wrap = el('label', 'h3cp-mask-kf-field');
      const input = el('input', 'h3ct-number h3cp-mask-kf-num');
      Object.assign(input, {type: 'number', ...attrs});
      markCommittedNumberInput(input);
      input.addEventListener('change', () => {
        this._updateMaskKeyframeField(field, input.value, input);
      });
      wrap.append(el('span', 'h3cp-label', labelText), input);
      setAccessibleLabel(input, {description});
      return {wrap, input};
    };

    const kfFrameField = makeMaskKfNumInput('frame', 'Frame', 'Mask keyframe frame', {step: '1'});
    const kfTxField = makeMaskKfNumInput('tx', 'Offset X', 'Mask keyframe offset X', {step: '1'});
    const kfTyField = makeMaskKfNumInput('ty', 'Offset Y', 'Mask keyframe offset Y', {step: '1'});
    const kfSxField = makeMaskKfNumInput('sx', 'Scale X', 'Mask keyframe scale X', {min: '0.01', step: '0.05'});
    const kfSyField = makeMaskKfNumInput('sy', 'Scale Y', 'Mask keyframe scale Y', {min: '0.01', step: '0.05'});
    const kfRotField = makeMaskKfNumInput('rot_deg', 'Rotate deg', 'Mask keyframe rotation degrees', {step: '1'});

    this.maskKfFrameInput = kfFrameField.input;
    this.maskKfTxInput = kfTxField.input;
    this.maskKfTyInput = kfTyField.input;
    this.maskKfSxInput = kfSxField.input;
    this.maskKfSyInput = kfSyField.input;
    this.maskKfRotInput = kfRotField.input;

    const maskKfGrid = el('div', 'h3cp-mask-kf-grid');
    maskKfGrid.append(
      kfFrameField.wrap,
      kfTxField.wrap,
      kfTyField.wrap,
      kfSxField.wrap,
      kfSyField.wrap,
      kfRotField.wrap,
    );
    this.maskKfEditorEl.append(this.maskKfFileRowEl, maskKfGrid);
    this.maskKeyframesEl.append(maskKfHead, this.maskKfListEl, this.maskKfEditorEl);

    this.maskStatusEl = el('p', 'h3cp-note');
    this.maskStatusEl.setAttribute('role', 'status');
    this.maskStatusEl.hidden = true;

    advMaskBody.append(
      maskHead,
      maskToolsRow,
      maskParamsRow,
      this.maskInlineHostEl,
      maskActionsRow,
      this.maskKeyframesEl,
    );
    this.advancedMaskDetailsEl.append(this.advancedMaskSummaryEl, advMaskBody);

    this.maskCardEl.append(
      boxesHead,
      this.visualBoxesChipsEl,
      this.lockToBoxesRowEl,
      this.lockChunkTipEl,
      this.advancedMaskDetailsEl,
      this.maskStatusEl,
    );
    this.tabPanels.edit.append(this.kindSectionEl, this.editAudioSlotEl, this.maskCardEl, this.promptWrapEl);

    // --- Tab 2: Settings ---
    // Group 1 — Blending & continuity
    this.settingsEl = el('div', 'h3cp-group');
    this.settingsBlendTitleEl = el('p', 'h3cp-group-title', 'Blending & continuity');

    this.exitSelect = el('select', 'h3ct-select');
    this.exitSelect.append(
      option('keep_ending', 'Keep original ending'),
      option('continue_to_end', 'Continue to end of clip'),
    );
    this.exitSelect.addEventListener('change', () => {
      const ctx = this._resolve();
      if (!ctx) return;
      const nextExit = this.exitSelect.value;
      const snapped = computeSnappedWindow(ctx.editor, ctx.boxIndex, ctx.patch, nextExit);
      this._update({
        exit_mode: nextExit,
        ...(snapped ? {snapped_start: snapped.snapped_start, snapped_end: snapped.snapped_end} : {}),
      });
    });
    this.exitFieldEl = el('div', 'h3cp-field');
    const exitLabelWrap = el('label', 'h3cp-field');
    exitLabelWrap.append(el('span', 'h3cp-label', 'After this patch'), this.exitSelect);
    bindLabeledControl({label: exitLabelWrap, control: this.exitSelect, description: 'Exit mode'});
    this.exitHintEl = el('p', 'h3cp-note', EXIT_MODE_HINTS.keep_ending);
    this.exitFieldEl.append(exitLabelWrap, this.exitHintEl);

    // Shared audio block: mounted in Edit tab for audio_patch ("Audio action") or Settings tab for visual patches ("Soundtrack")
    this.audioBlockEl = el('div', 'h3cp-group');
    this.audioSelect = el('select', 'h3ct-select');
    this.audioSelect.addEventListener('change', () => {
      this._update({audio_mode: this.audioSelect.value});
    });
    this.audioLabelEl = el('span', 'h3cp-label', 'Soundtrack');
    this.audioFieldEl = el('label', 'h3cp-field');
    this.audioFieldEl.append(this.audioLabelEl, this.audioSelect);
    bindLabeledControl({label: this.audioFieldEl, control: this.audioSelect, description: 'Audio mode'});
    this.audioHintEl = el('p', 'h3cp-note');
    this.audioExtraEl = el('div', 'h3cp-audio-mode-extra');
    this.audioExtraEl.hidden = true;
    this.audioBlockEl.append(this.audioFieldEl, this.audioHintEl, this.audioExtraEl);

    this.settingsAudioSlotEl = el('div', 'h3cp-section');
    this.settingsAudioSlotEl.append(this.audioBlockEl);

    this.fadeInInput = el('input', 'h3ct-number h3cp-num');
    Object.assign(this.fadeInInput, {type: 'number', min: '0', max: String(model.MAX_PATCH_FADE), step: '1'});
    markCommittedNumberInput(this.fadeInInput);
    this.fadeInInput.addEventListener('change', () => {
      const val = Math.max(0, Math.min(model.MAX_PATCH_FADE, Math.round(Number(this.fadeInInput.value) || 0)));
      this.fadeInInput.value = String(val);
      this._update({fade_in: val});
      markCommittedNumberInput(this.fadeInInput);
    });

    this.fadeOutInput = el('input', 'h3ct-number h3cp-num');
    Object.assign(this.fadeOutInput, {type: 'number', min: '0', max: String(model.MAX_PATCH_FADE), step: '1'});
    markCommittedNumberInput(this.fadeOutInput);
    this.fadeOutInput.addEventListener('change', () => {
      const val = Math.max(0, Math.min(model.MAX_PATCH_FADE, Math.round(Number(this.fadeOutInput.value) || 0)));
      this.fadeOutInput.value = String(val);
      this._update({fade_out: val});
      markCommittedNumberInput(this.fadeOutInput);
    });

    this.fadeRowEl = el('div', 'h3cp-fade-wrap');
    const fadeInputsRow = el('div', 'h3cp-fade-row');
    const fadeInField = el('label', 'h3cp-fade-item');
    fadeInField.append(el('span', 'h3cp-label', 'Fade In'), this.fadeInInput, el('span', 'h3cp-label', 'f'));
    bindLabeledControl({label: fadeInField, control: this.fadeInInput, description: 'Fade in frames'});
    const fadeOutField = el('label', 'h3cp-fade-item');
    fadeOutField.append(el('span', 'h3cp-label', 'Fade Out'), this.fadeOutInput, el('span', 'h3cp-label', 'f'));
    bindLabeledControl({label: fadeOutField, control: this.fadeOutInput, description: 'Fade out frames'});
    fadeInputsRow.append(fadeInField, fadeOutField);
    this.fadeRowEl.append(el('span', 'h3cp-label', 'Edge blend'), fadeInputsRow);

    this.loosenInput = el('input');
    this.loosenInput.type = 'checkbox';
    this.loosenInput.addEventListener('change', () => {
      this._update({ref_mode: this.loosenInput.checked ? 'no_video_ref' : 'video_ref'});
    });
    this.loosenFieldEl = el('label', 'h3cp-loosen-field');
    this.loosenFieldEl.title = 'Omit the original @chunk video reference so H3 can change dialogue lip-sync or major blocking freely';
    this.loosenFieldEl.append(this.loosenInput, el('span', null, 'Allow major motion or lip-sync changes (drop @chunk video lock)'));
    bindLabeledControl({label: this.loosenFieldEl, control: this.loosenInput, description: this.loosenFieldEl.title});

    this.settingsEl.append(this.settingsBlendTitleEl, this.exitFieldEl, this.settingsAudioSlotEl, this.fadeRowEl, this.loosenFieldEl);

    // Group 2 — Render & seed (hidden for instant CPU Mute/Duck/Take patches)
    this.renderWrapEl = el('div', 'h3cp-group');
    this.renderGroupTitleEl = el('p', 'h3cp-group-title', 'Render & seed');
    const renderRow = el('div', 'h3cp-render-grid');

    this.takesSelect = el('select', 'h3ct-select h3ctk-count h3cp-takes-select');
    this.takesSelect.setAttribute('aria-label', 'Patch takes');
    for (let n = 1; n <= MAX_TAKES; n += 1) this.takesSelect.append(option(String(n), String(n)));
    this.takesSelect.value = '1';
    this.takesSelect.addEventListener('change', () => {
      this._syncRenderButtonLabel();
    });
    const takesField = el('label', 'h3cp-field-inline');
    takesField.append(el('span', 'h3cp-label', 'Takes'), this.takesSelect);

    this.seedInput = el('input', 'h3ct-number h3cp-seed');
    Object.assign(this.seedInput, {type: 'text', inputMode: 'numeric', placeholder: 'auto'});
    this.seedInput.setAttribute('aria-label', 'Patch seed');
    this.seedInput.addEventListener('change', () => {
      const raw = String(this.seedInput.value ?? '').trim();
      if (raw === '') {
        this.seedInput.setCustomValidity?.('');
        this._update({seed: null});
        return;
      }
      const parsed = model.parseState(`{"boxes":[{"seed":${JSON.stringify(raw)}}]}`).boxes[0].seed;
      if (parsed === undefined) {
        this.seedInput.setCustomValidity?.('Use an unsigned 64-bit integer.');
        if (this.seedInput.isConnected) this.seedInput.reportValidity?.();
        return;
      }
      this.seedInput.setCustomValidity?.('');
      this._update({seed: parsed});
    });

    this.rollSeedBtn = button('', 'Roll a new random seed for this patch', () => {
      this._update({seed: model.newSeed()});
    });
    decorateIcon(this.rollSeedBtn, 'shuffle', 'Roll patch seed');
    this.rollSeedBtn.title = 'Roll a new random seed for this patch';

    const seedGroup = el('div', 'h3cp-seed-group');
    const seedLabel = el('span', 'h3cp-label', 'Seed');
    seedGroup.append(seedLabel, this.seedInput, this.rollSeedBtn);

    this.seedModeSelect = el('select', 'h3ct-select h3cp-seed-mode');
    this.seedModeSelect.setAttribute('aria-label', 'Patch seed mode');
    this.seedModeSelect.append(option('fixed', 'Fixed'), option('randomize', 'Randomize'));
    this.seedModeSelect.addEventListener('change', () => {
      this._update({seed_mode: this.seedModeSelect.value});
    });

    renderRow.append(takesField, seedGroup, this.seedModeSelect);
    this.snappedEl = el('p', 'h3cp-snapped');
    this.renderWrapEl.append(this.renderGroupTitleEl, renderRow, this.snappedEl);

    this.tabPanels.settings.append(this.settingsEl, this.renderWrapEl);

    // --- Tab 3: Takes ---
    this.takesSlotEl = el('div', 'h3cp-takes-slot');
    this.takesSlotEl.addEventListener('h3c-takes-listed', () => this._syncTakesTabBadge());
    this.takesEmptyEl = el('p', 'h3cp-takes-empty', 'No rendered takes for this patch yet. Click Render patch below to generate one.');
    this.tabPanels.takes.append(this.takesEmptyEl, this.takesSlotEl);

    // D. Sticky Primary Footer Action Bar
    this.footerEl = el('div', 'h3cp-footer');
    this.renderBtn = button('', 'Queue GPU render for this patch', () => this.renderChunk(), 'h3ct-primary h3cp-render-btn');
    decorateIcon(this.renderBtn, 'play', 'Render patch', {text: true});
    this.renderBtn.title = 'Queue GPU render for this patch';
    this.renderHintEl = el('p', 'h3cp-note h3cp-render-hint');
    this.renderHintEl.hidden = true;
    this.noteEl = el('p', 'h3cp-note');
    this.noteEl.setAttribute('role', 'status');
    this.noteEl.hidden = true;
    this.footerEl.append(this.renderBtn, this.renderHintEl, this.noteEl);

    this.contentEl.append(
      this.headerEl,
      this.staleBannerEl,
      this.modeSwitcherEl,
      this.tabsEl,
      this.tabPanels.edit,
      this.tabPanels.settings,
      this.tabPanels.takes,
      this.footerEl,
    );
    this.setTab(this.activeTab);
  }

  _ensureTakesPanel(editor) {
    if (!editor) return null;
    if (this.takesPanel && this._takesPanelEditor === editor) return this.takesPanel;
    this._takesPanelEditor = editor;
    this.takesPanel = new TakesPanel(editor, {target: 'patch'});
    this.takesSlotEl.replaceChildren(this.takesPanel.root);
    return this.takesPanel;
  }

  render() {
    const ctx = this._resolve();
    if (!ctx) {
      this.closeVisualBoxesOverlay({rerender: false});
      this.closeMaskEditor({restoreFocus: false, force: true});
      if (this._maskTargetKey !== null) {
        this._resetMaskCanvasState({resetParams: true});
        this._maskTargetKey = null;
      }
      this._kindSectionKey = null;
      this._audioExtraKey = null;
      this.emptyEl.hidden = false;
      this.contentEl.hidden = true;
      return;
    }
    const currentKey = `${ctx.box.id}:${ctx.patch.id}`;
    if (this._maskTargetKey !== currentKey) {
      this.closeVisualBoxesOverlay({rerender: false});
      this.closeMaskEditor({restoreFocus: false, force: true});
      this._resetMaskCanvasState({resetParams: true});
      this._maskTargetKey = currentKey;
    }
    this.emptyEl.hidden = true;
    this.contentEl.hidden = false;

    const {editor, box, boxIndex, patch, patchStatus, isStale, readOnly} = ctx;
    const kindSpec = this.getKindSpec(patch.kind) ?? this.getKindSpec('ai_chunk');
    const audioSpec = this.getAudioModeSpec(patch.audio_mode);
    const usesGpu = audioSpec ? audioSpec.usesGpu !== false : (patch.kind !== 'take');
    const evalFlag = (flag, fallback) => (typeof flag === 'function' ? Boolean(flag(patch, ctx)) : flag ?? fallback);

    const showStale = isStale
      && evalFlag(kindSpec?.showStaleBanner, patch.kind !== 'take')
      && !(audioSpec?.suppressStale ?? !usesGpu);
    const showPrompt = evalFlag(kindSpec?.showPrompt, patch.kind !== 'take') && usesGpu;
    const showExitMode = evalFlag(kindSpec?.showExitMode, patch.kind === 'ai_chunk' || patch.kind === 'keyframe_chunk') && usesGpu;
    const showAiAssist = showPrompt && evalFlag(audioSpec?.showAiAssist ?? kindSpec?.showAiAssist, showExitMode);
    const showLoosenRef = evalFlag(kindSpec?.showLoosenRef, patch.kind === 'ai_chunk' || patch.kind === 'keyframe_chunk') && usesGpu;
    const showFades = evalFlag(kindSpec?.showFades, patch.kind !== 'audio_patch');
    const showRenderControls = evalFlag(kindSpec?.showRenderControls, patch.kind !== 'take') && usesGpu;
    const showPatchTakes = evalFlag(kindSpec?.showPatchTakes, patch.kind !== 'take') && usesGpu;
    const isAudioPatch = patch.kind === 'audio_patch';

    const renderCtx = {
      inspector: this,
      editor,
      box,
      boxIndex,
      patch,
      patchStatus,
      isStale,
      readOnly,
      updatePatch: (updates, opts) => this._update(updates, opts),
      commit: () => editor.commit(),
      refresh: () => this.render(),
    };

    // A. Header bar: ← Clip N + icon action buttons + plain human time range
    setIconLabel(this.backBtn, `Clip ${boxIndex + 1}`);
    this.backBtn.title = `Back to Clip ${boxIndex + 1}`;

    const isBypassed = Boolean(patch.bypass);
    this.bypassBtn.setAttribute('aria-pressed', String(isBypassed));
    if (this._bypassIconState !== isBypassed) {
      this._bypassIconState = isBypassed;
      decorateIcon(this.bypassBtn, isBypassed ? 'eyeOff' : 'eye', isBypassed ? 'Bypassed' : 'Bypass');
    }
    this.bypassBtn.title = isBypassed
      ? 'Patch bypassed — click to re-enable'
      : 'Toggle patch bypass for A/B comparison against the base clip';
    this.bypassBtn.disabled = readOnly;

    const promo = model.patchPromotionEligibility(patch, {
      patchCreated: patchStatus?.created ?? null,
      patchCreatedById: editor.patchCreatedMapFor?.(boxIndex) ?? null,
    });
    this.promoteBtn.disabled = readOnly || !promo.eligible;
    this.promoteBtn.title = promo.eligible
      ? 'Promote this patch into a standalone clip on the timeline'
      : promo.reason;
    this.deleteBtn.disabled = readOnly;

    const frames = Math.max(0, patch.out_frame - patch.in_frame);
    setText(
      this.rangeEl,
      `Patch on Clip ${boxIndex + 1} · ${model.seconds(patch.in_frame)}s–${model.seconds(patch.out_frame)}s (${frames}f)`,
    );
    this.rangeEl.title = `Clip ${boxIndex + 1} frames f${patch.in_frame}–f${patch.out_frame} (${frames}f)`;

    // Stale banner (disabled state & tooltip synced below once activeTab is finalized)
    this.staleBannerEl.hidden = !showStale;

    // B. Iconic Patch Type Segmented Control
    const editableKinds = patch.kind === 'take' ? [] : this.editableKinds();
    this.modeSwitcherEl.hidden = editableKinds.length < 2;
    if (!this.modeSwitcherEl.hidden) {
      const switcherKey = editableKinds.map((spec) => `${spec.kind}:${spec.label || spec.kind}:${spec.icon || ''}`).join('|');
      if (this._modeSwitcherKey !== switcherKey) {
        this._modeSwitcherKey = switcherKey;
        this._modeSwitcherButtons.clear();
        this.modeSwitcherEl.replaceChildren(...editableKinds.map((spec) => {
          const label = spec.label || spec.kind;
          const btn = button('', `Switch patch mode to ${label}`, () => {
            const live = this._resolve();
            if (!live || live.readOnly || live.patch.kind === spec.kind) return;
            if (spec.kind === 'audio_patch') {
              this._update({kind: 'audio_patch', fade_in: 0, fade_out: 0});
            } else {
              const nextExit = live.patch.exit_mode ?? 'keep_ending';
              const nextSnapped = computeSnappedWindow(
                live.editor,
                live.boxIndex,
                {...live.patch, kind: spec.kind, exit_mode: nextExit},
                nextExit,
              );
              const extra = nextSnapped ? {snapped_start: nextSnapped.snapped_start, snapped_end: nextSnapped.snapped_end} : {};
              if (spec.kind === 'keyframe_chunk') {
                const localPlay = clipLocalPlayhead(this, live.editor, live.boxIndex);
                const nextGuide = Number.isInteger(live.patch.guide_frame)
                  ? live.patch.guide_frame
                  : (localPlay != null ? Math.max(live.patch.in_frame, Math.min(live.patch.out_frame - 1, localPlay)) : live.patch.in_frame);
                this._update({kind: 'keyframe_chunk', guide_frame: nextGuide, ...extra});
              } else {
                this._update({kind: spec.kind, ...extra});
              }
            }
            this.studio?.renderNavigation?.();
          });
          if (spec.icon) {
            decorateIcon(btn, spec.icon, label, {text: true});
            btn.title = `Switch patch mode to ${label}`;
          } else {
            setText(btn, label);
          }
          btn.dataset.patchKind = spec.kind;
          this._modeSwitcherButtons.set(spec.kind, btn);
          return btn;
        }));
      }
      for (const spec of editableKinds) {
        const btn = this._modeSwitcherButtons.get(spec.kind);
        if (!btn) continue;
        btn.setAttribute('aria-pressed', String(patch.kind === spec.kind));
        btn.disabled = readOnly;
      }
    }

    // --- Tab 1: Edit ---
    // Kind-specific custom section (Promoted Take summary, Fix frame Step 1 card)
    const nextKindKey = `${box.id}:${patch.id}:${patch.kind}`;
    const reuseKindDom = Boolean(kindSpec?.preserveDom)
      && this._kindSectionSpec === kindSpec
      && this._kindSectionKey === nextKindKey;
    if (!reuseKindDom) {
      this.kindSectionEl.replaceChildren();
      this.kindSectionEl._h3cpNodes = null;
      this._kindSectionSpec = kindSpec ?? null;
      this._kindSectionKey = nextKindKey;
    }
    if (typeof kindSpec?.render === 'function') {
      kindSpec.render(this.kindSectionEl, renderCtx);
    }
    this.kindSectionEl.hidden = this.kindSectionEl.childNodes.length === 0;

    // Shared Audio block placement & contents (Edit tab for audio_patch, Settings tab for visual patches)
    const availableAudioModes = this.audioModesForKind(patch.kind);
    const currentAudioIds = Array.from(this.audioSelect.options, (opt) => opt.value);
    const nextAudioIds = availableAudioModes.map((spec) => spec.id);
    if (currentAudioIds.length !== nextAudioIds.length || currentAudioIds.some((id, i) => id !== nextAudioIds[i])) {
      this.audioSelect.replaceChildren(...availableAudioModes.map((spec) => option(spec.id, spec.label || spec.id)));
    }
    setText(this.audioLabelEl, isAudioPatch ? 'Audio action' : 'Soundtrack');
    this.audioFieldEl.hidden = availableAudioModes.length === 0;
    if (availableAudioModes.length > 0) {
      this.audioSelect.value = patch.audio_mode ?? availableAudioModes[0].id;
      this.audioSelect.disabled = readOnly;
    }
    const hintText = audioSpec?.hint || audioSpec?.description || '';
    setText(this.audioHintEl, hintText);
    this.audioHintEl.hidden = !hintText;

    const nextAudioKey = `${box.id}:${patch.id}:${patch.audio_mode ?? ''}`;
    const reuseAudioDom = Boolean(audioSpec?.preserveDom)
      && this._audioExtraSpec === audioSpec
      && this._audioExtraKey === nextAudioKey;
    if (!reuseAudioDom) {
      this.audioExtraEl.replaceChildren();
      this.audioExtraEl._h3cpNodes = null;
      this._audioExtraSpec = audioSpec ?? null;
      this._audioExtraKey = nextAudioKey;
    }
    if (typeof audioSpec?.renderControls === 'function') {
      audioSpec.renderControls(this.audioExtraEl, renderCtx);
    }
    this.audioExtraEl.hidden = this.audioExtraEl.childNodes.length === 0;

    const hasAudioBlock = !this.audioFieldEl.hidden || !this.audioHintEl.hidden || !this.audioExtraEl.hidden;
    this.audioBlockEl.hidden = !hasAudioBlock;
    const targetAudioSlot = isAudioPatch ? this.editAudioSlotEl : this.settingsAudioSlotEl;
    if (this.audioBlockEl.parentNode !== targetAudioSlot) {
      targetAudioSlot.append(this.audioBlockEl);
    }
    this.editAudioSlotEl.hidden = !isAudioPatch || !hasAudioBlock;
    this.settingsAudioSlotEl.hidden = isAudioPatch || !hasAudioBlock;

    // Prompt, collapsible reference chips, AI Assist
    this.promptWrapEl.hidden = !showPrompt;
    this.aiAssistEl.hidden = !showAiAssist;
    if (showPrompt) {
      const isKeyframe = patch.kind === 'keyframe_chunk';
      setText(
        this.promptLabelEl,
        isAudioPatch ? 'What should it sound like?' : isKeyframe ? 'Step 2: Motion prompt' : 'What should change?',
      );
      this.promptEl.placeholder = isAudioPatch
        ? 'Describe the ambience, sound effects, or dialogue for this part…'
        : isKeyframe
          ? 'Describe how the clip should move around the guide frame…'
          : 'Describe what to change in this part of the clip…';

      const loosened = (patch.ref_mode ?? 'video_ref') === 'no_video_ref';
      const chips = [];
      if (showLoosenRef) {
        const chunkChip = button(
          '@chunk',
          loosened
            ? '@chunk is loosened (disabled) — uncheck "Allow major motion or lip-sync changes" in Settings to include the original chunk video'
            : 'Insert @chunk (maps automatically to <Video 1> and shifts external @videoN refs)',
          () => this.insertReference('@chunk'),
          `h3cp-chunk-chip${loosened ? ' loosened' : ''}`,
        );
        chunkChip.disabled = readOnly || loosened;
        chips.push(chunkChip);
      }
      const allRefOpts = editor.referenceOptions?.() ?? [];
      const refOpts = isAudioPatch
        ? allRefOpts.filter((ref) => /^audio\d+$/i.test(String(ref?.name ?? '')))
        : allRefOpts;
      for (const ref of refOpts) {
        const chip = button(`@${ref.name}`, `Insert @${ref.name}${ref.title ? ` (${ref.title})` : ''}`, () => {
          this.insertReference(`@${ref.name}`);
        });
        chip.disabled = readOnly;
        chips.push(chip);
      }
      this.chipsEl.replaceChildren(...chips);
      this.refsDetailsEl.hidden = chips.length === 0;
      setText(this.refsSummaryEl, chips.length ? `Insert reference (${chips.length})` : 'Insert reference');

      if (document.activeElement !== this.promptEl) {
        this.promptEl.value = patch.prompt ?? '';
      }
      this.promptEl.disabled = readOnly;

      if (showAiAssist) {
        this.mediaModeSelect.value = this.mediaMode;
        this.mediaModeSelect.disabled = readOnly || this.aiBusy;
        setText(this.mediaRouteEl, formatMediaRouteCaption(this._effectiveMediaRoute(), this.mediaMode));

        const history = Array.isArray(patch.ai_history) ? patch.ai_history : [];
        this.aiHistoryEl.hidden = !history.length;
        if (history.length) {
          this.aiHistoryEl.replaceChildren(...history.map((turn) => {
            const role = turn.role === 'user' ? 'user' : 'assistant';
            const prefix = role === 'user' ? 'You: ' : 'AI: ';
            return el('div', `h3cp-ai-turn ${role}`, `${prefix}${turn.content ?? turn.prompt ?? ''}`);
          }));
        } else if (this.aiHistoryEl.firstChild) {
          this.aiHistoryEl.replaceChildren();
        }
        this.aiInput.disabled = readOnly || this.aiBusy;
        this.aiAskBtn.disabled = readOnly || this.aiBusy;
        this.aiClearBtn.hidden = !history.length;
        this.aiClearBtn.disabled = readOnly || this.aiBusy || !history.length;
      }
    }

    // Unified Visual boxes & region lock card (visible for visual AI patches: ai_chunk and keyframe_chunk)
    const showSpatialMask = patch.kind === 'ai_chunk' || patch.kind === 'keyframe_chunk';
    this.maskCardEl.hidden = !showSpatialMask;
    if ((!showSpatialMask || readOnly) && this._maskOpen) {
      this.closeMaskEditor({restoreFocus: false, force: true});
    }
    if (!showSpatialMask && this._boxesOverlayOpen) {
      this.closeVisualBoxesOverlay();
    }
    if (showSpatialMask) {
      const reqKey = `${box.id}:${patch.id}`;
      const existingMask = patch.spatial_mask;
      const visualBoxes = Array.isArray(patch.visual_boxes) ? patch.visual_boxes : [];
      const hasChangeBoxes = visualBoxes.some((b) => b?.intent === 'change');
      const isLockedToBoxes = Boolean(patch.lock_to_boxes);

      if (this._advMaskAutoKey !== reqKey) {
        this._advMaskAutoKey = reqKey;
        if (this.advancedMaskDetailsEl) {
          this.advancedMaskDetailsEl.open = Boolean(existingMask && !isLockedToBoxes);
        }
      }

      if (this.visualBoxesToggleBtn) {
        this.visualBoxesToggleBtn.disabled = readOnly || this._maskBusy;
        this.visualBoxesToggleBtn.setAttribute('aria-pressed', String(this._boxesOverlayOpen));
      }
      if (this.visualBoxesBadgeEl) {
        this.visualBoxesBadgeEl.hidden = visualBoxes.length === 0;
        setText(this.visualBoxesBadgeEl, visualBoxes.length ? `Boxes (${visualBoxes.length})` : '');
      }
      if (this.visualBoxesClearBtn) {
        this.visualBoxesClearBtn.hidden = visualBoxes.length === 0;
        this.visualBoxesClearBtn.disabled = readOnly || this._maskBusy || visualBoxes.length === 0;
      }
      if (this.visualBoxesChipsEl) {
        this.visualBoxesChipsEl.hidden = visualBoxes.length === 0;
        if (!visualBoxes.length) {
          this.visualBoxesChipsEl.replaceChildren();
        } else {
          this.visualBoxesChipsEl.replaceChildren(...visualBoxes.map((b) => {
            const firstFrame = b.keyframes?.[0]?.frame ?? patch.in_frame;
            const intentLabel = b.intent === 'keep' ? 'Keep' : 'Change';
            const notePreview = b.note
              ? ` · "${b.note.length > 28 ? `${b.note.slice(0, 27)}…` : b.note}"`
              : '';
            const chip = el('span', `h3cp-box-chip is-${b.intent === 'keep' ? 'keep' : 'change'}`);
            const focusBtn = el('button', 'h3cp-box-chip-btn');
            focusBtn.type = 'button';
            setText(focusBtn, `#${b.id} ${intentLabel} · f${firstFrame}${notePreview}`);
            focusBtn.title = `Jump to f${firstFrame} and select box #${b.id}`;
            focusBtn.disabled = readOnly || this._maskBusy;
            focusBtn.addEventListener('click', () => {
              const cur = this._resolve();
              if (!cur) return;
              if (!this._boxesOverlayOpen) this.openVisualBoxesOverlay();
              this.studio?.seekClipLocalFrame?.(cur.box.id, firstFrame);
              this.studio?._stageAnnotations?.selectBox?.(b.id);
            });
            const removeBtn = el('button', 'h3cp-box-remove h3c-target-24', '×');
            removeBtn.type = 'button';
            removeBtn.setAttribute('aria-label', `Remove box #${b.id}`);
            removeBtn.title = `Remove box #${b.id}`;
            removeBtn.disabled = readOnly || this._maskBusy;
            removeBtn.addEventListener('click', () => {
              const cur = this._resolve();
              if (!cur || cur.readOnly) return;
              const remaining = (cur.patch.visual_boxes ?? []).filter((item) => item.id !== b.id);
              const stillHasChange = remaining.some((item) => item.intent === 'change');
              const updates = {visual_boxes: remaining.length ? remaining : null};
              const clearingLock = Boolean(cur.patch.lock_to_boxes && !stillHasChange);
              if (clearingLock) {
                updates.lock_to_boxes = false;
                updates.spatial_mask = null;
              }
              const updated = this._update(updates);
              if (!updated) return;
              if (clearingLock) {
                this._boxMaskDirtyKeys.delete(reqKey);
              }
              if (this._boxesOverlayOpen) {
                this.studio?._stageAnnotations?.setBoxes?.(remaining);
              }
              if (cur.patch.lock_to_boxes && stillHasChange) {
                this.compileMaskFromBoxes(cur.box.id, cur.patch.id);
              }
            });
            chip.append(focusBtn, removeBtn);
            return chip;
          }));
        }
      }

      if (this.lockToBoxesInput) {
        this.lockToBoxesInput.checked = isLockedToBoxes;
        this.lockToBoxesInput.disabled = readOnly || this._maskBusy || !hasChangeBoxes;
        this.lockToBoxesInput.title = hasChangeBoxes
          ? 'Compile red Change boxes into a spatial mask locking pixels outside them'
          : 'Draw at least one red Change box to lock pixels outside it';
      }
      if (this.boxFeatherInput) {
        if (isLockedToBoxes && existingMask && document.activeElement !== this.boxFeatherInput) {
          this._boxFeatherPx = Number(existingMask.feather_px ?? 16);
          this.boxFeatherInput.value = String(this._boxFeatherPx);
        } else if (document.activeElement !== this.boxFeatherInput) {
          this.boxFeatherInput.value = String(this._boxFeatherPx);
        }
        this.boxFeatherInput.disabled = readOnly || this._maskBusy || !hasChangeBoxes;
      }
      if (this.lockChunkTipEl) {
        const showTip = isLockedToBoxes && (patch.ref_mode ?? 'video_ref') === 'video_ref';
        this.lockChunkTipEl.hidden = !showTip;
      }

      if (existingMask) {
        if (document.activeElement !== this.maskFeatherInput) {
          this._maskFeatherPx = Number(existingMask.feather_px ?? 0);
          this.maskFeatherInput.value = String(this._maskFeatherPx);
        }
        if (document.activeElement !== this.maskDilationInput
            || this.maskDilationInput.value === this.maskDilationInput.dataset.h3cCommittedValue) {
          this._maskDilationPx = Number(existingMask.dilation_px ?? 0);
          this.maskDilationInput.value = String(this._maskDilationPx);
          markCommittedNumberInput(this.maskDilationInput);
        }
        this._maskInvert = Boolean(existingMask.invert);
        this.maskInvertInput.checked = this._maskInvert;
      } else {
        if (document.activeElement !== this.maskFeatherInput) {
          this.maskFeatherInput.value = String(this._maskFeatherPx);
        }
        if (document.activeElement !== this.maskDilationInput
            || this.maskDilationInput.value === this.maskDilationInput.dataset.h3cCommittedValue) {
          this.maskDilationInput.value = String(this._maskDilationPx);
          markCommittedNumberInput(this.maskDilationInput);
        }
        this.maskInvertInput.checked = this._maskInvert;
      }
      const maskControlsDisabled = readOnly || this._maskBusy || !existingMask;
      setText(this.maskToggleBtn, this._maskOpen ? 'Close mask editor' : 'Edit brush mask on Stage');
      this.maskToggleBtn.setAttribute('aria-pressed', String(this._maskOpen));
      this.maskToggleBtn.disabled = readOnly || this._maskBusy;
      for (const [id, btn] of this._maskToolButtons) {
        btn.setAttribute('aria-pressed', String(id === this._maskTool));
        btn.disabled = readOnly || this._maskBusy;
      }
      this.maskBrushInput.disabled = readOnly || this._maskBusy;
      this.maskFeatherInput.disabled = readOnly || this._maskBusy;
      this.maskDilationInput.disabled = maskControlsDisabled;
      this.maskInvertInput.disabled = readOnly || this._maskBusy;
      this.maskSaveBtn.disabled = readOnly || this._maskBusy;
      this.maskUploadBtn.disabled = readOnly || this._maskBusy;
      this.maskFileInput.disabled = readOnly || this._maskBusy;
      this.maskClearBtn.disabled = readOnly || this._maskBusy || (!existingMask && !this._hasVisibleMaskContent());
      this._syncMaskToolbarState();

      const maskKfs = existingMask ? maskKeyframesOf(patch) : [];
      const activeMaskKf = existingMask ? this._activeMaskKeyframe(box.id, patch) : null;
      const maskKfListKey = `${box.id}:${patch.id}:${maskKfs.map((kf) => `${kf.frame}:${kf.file?.filename ? 1 : 0}`).join(',')}`;
      let focusedInsideMaskKfList = false;
      let focusedMaskKfFrame = null;
      if (this._maskKfListKey !== maskKfListKey) {
        const focusOrigin = captureFocusOrigin();
        if (focusOrigin && this.maskKfListEl.contains?.(focusOrigin)) {
          focusedInsideMaskKfList = true;
          focusedMaskKfFrame = focusOrigin.dataset?.maskKeyframeFrame ?? null;
        }
        this._maskKfListKey = maskKfListKey;
        this.maskKfListEl.replaceChildren(...maskKfs.map((kf) => {
          const hasFile = Boolean(kf.file?.filename);
          const chip = button(
            `f${kf.frame}`,
            hasFile
              ? `Select mask keyframe at frame f${kf.frame} (file override: ${kf.file.filename})`
              : `Select mask keyframe at frame f${kf.frame}`,
            () => this.selectMaskKeyframe(kf.frame),
            `h3cp-kf-anchor-chip${hasFile ? ' has-image' : ''}`,
          );
          chip.dataset.maskKeyframeFrame = String(kf.frame);
          return chip;
        }));
      }
      const activeFrameStr = activeMaskKf != null ? String(activeMaskKf.frame) : null;
      for (const chip of this.maskKfListEl.childNodes) {
        if (!chip || chip.nodeType !== 1) continue;
        const isSelected = activeFrameStr != null && chip.dataset?.maskKeyframeFrame === activeFrameStr;
        chip.setAttribute('aria-pressed', String(isSelected));
        chip.disabled = maskControlsDisabled;
      }
      this.maskKfListEl.hidden = maskKfs.length === 0;
      const canAddMaskKf = Boolean(existingMask) && nextAvailableMaskKeyframeFrame(patch) != null;
      this.maskKfAddBtn.disabled = maskControlsDisabled || !canAddMaskKf;
      this.maskKfRemoveBtn.disabled = maskControlsDisabled || !activeMaskKf;
      if (focusedInsideMaskKfList) {
        const matchingChip = focusedMaskKfFrame != null ? this._findMaskKeyframeChip(focusedMaskKfFrame) : null;
        const activeChip = activeMaskKf != null ? this._findMaskKeyframeChip(activeMaskKf.frame) : null;
        restoreFocus(matchingChip ?? activeChip, this.maskKfAddBtn);
      }

      const renderedMaskKfKey = `${box.id}:${patch.id}:${activeMaskKf ? activeMaskKf.frame : 'none'}`;
      const maskKfSwitched = this._renderedMaskKfKey !== renderedMaskKfKey;
      this._renderedMaskKfKey = renderedMaskKfKey;
      this.maskKfEditorEl.hidden = !activeMaskKf;
      if (activeMaskKf) {
        const minKfFrame = patch.in_frame;
        const maxKfFrame = Math.max(minKfFrame, patch.out_frame - 1);
        this.maskKfFrameInput.min = String(minKfFrame);
        this.maskKfFrameInput.max = String(maxKfFrame);
        const syncKfNum = (inputEl, val) => {
          if (maskKfSwitched || document.activeElement !== inputEl || inputEl.value === inputEl.dataset.h3cCommittedValue) {
            inputEl.value = String(val);
            markCommittedNumberInput(inputEl);
          }
          inputEl.disabled = maskControlsDisabled;
        };
        syncKfNum(this.maskKfFrameInput, activeMaskKf.frame);
        syncKfNum(this.maskKfTxInput, activeMaskKf.tx);
        syncKfNum(this.maskKfTyInput, activeMaskKf.ty);
        syncKfNum(this.maskKfSxInput, activeMaskKf.sx);
        syncKfNum(this.maskKfSyInput, activeMaskKf.sy);
        syncKfNum(this.maskKfRotInput, activeMaskKf.rot_deg);

        const overrideFilename = activeMaskKf.file?.filename ?? '';
        const kfLabel = `f${activeMaskKf.frame}`;
        setText(this.maskKfFileBadgeEl, overrideFilename ? `File override: ${overrideFilename}` : '');
        this.maskKfFileBadgeEl.hidden = !overrideFilename;
        this.maskKfFileActionsEl.setAttribute('aria-label', `Keyframe mask override actions for ${kfLabel}`);
        this.maskKfPaintBtn.setAttribute('aria-label', `Paint mask override for ${kfLabel}`);
        this.maskKfUploadBtn.setAttribute('aria-label', `Upload mask override PNG for ${kfLabel}`);
        this.maskKfClearFileBtn.setAttribute('aria-label', `Clear mask override for ${kfLabel}`);
        this.maskKfPaintBtn.disabled = maskControlsDisabled;
        this.maskKfUploadBtn.disabled = maskControlsDisabled;
        this.maskKfFileInput.disabled = maskControlsDisabled;
        this.maskKfClearFileBtn.disabled = maskControlsDisabled || !overrideFilename;
      } else {
        this.maskKfFileBadgeEl.hidden = true;
        this.maskKfFileActionsEl.setAttribute('aria-label', 'Keyframe mask override actions');
        this.maskKfPaintBtn.setAttribute('aria-label', 'Paint mask override for selected keyframe');
        this.maskKfUploadBtn.setAttribute('aria-label', 'Upload mask override PNG for selected keyframe');
        this.maskKfClearFileBtn.setAttribute('aria-label', 'Clear mask override for selected keyframe');
        this.maskKfPaintBtn.disabled = true;
        this.maskKfUploadBtn.disabled = true;
        this.maskKfFileInput.disabled = true;
        this.maskKfClearFileBtn.disabled = true;
        for (const inputEl of [
          this.maskKfFrameInput,
          this.maskKfTxInput,
          this.maskKfTyInput,
          this.maskKfSxInput,
          this.maskKfSyInput,
          this.maskKfRotInput,
        ]) {
          inputEl.disabled = true;
        }
      }

      const mNote = this._maskNotes.get(`${box.id}:${patch.id}`);
      let statusText = mNote?.text ?? '';
      let statusProblem = Boolean(mNote?.problem);
      if (!statusText && existingMask?.file?.filename) {
        const details = [`feather ${existingMask.feather_px ?? 0}px`];
        const dilationVal = Number(existingMask.dilation_px ?? 0);
        if (Number.isFinite(dilationVal) && dilationVal > 0) {
          details.push(`dilation ${dilationVal}px`);
        }
        if (existingMask.invert) {
          details.push('inverted');
        }
        if (maskKfs.length > 0) {
          details.push(`${maskKfs.length} ${maskKfs.length === 1 ? 'keyframe' : 'keyframes'}`);
        }
        statusText = `Mask active: ${existingMask.file.filename} (${details.join(', ')}).`;
        statusProblem = false;
      }
      setText(this.maskStatusEl, statusText);
      this.maskStatusEl.classList.toggle('problem', statusProblem);
      this.maskStatusEl.hidden = !statusText;
    }

    // --- Tab 2: Settings ---
    // Group 1 — Blending & continuity
    this.exitFieldEl.hidden = !showExitMode;
    const exitValue = patch.exit_mode ?? 'keep_ending';
    this.exitSelect.value = exitValue;
    this.exitSelect.disabled = readOnly;
    setText(this.exitHintEl, EXIT_MODE_HINTS[exitValue] ?? '');

    this.loosenFieldEl.hidden = !showLoosenRef;
    this.loosenInput.checked = (patch.ref_mode ?? 'video_ref') === 'no_video_ref';
    this.loosenInput.disabled = readOnly;

    this.fadeRowEl.hidden = !showFades;
    if (document.activeElement !== this.fadeInInput || this.fadeInInput.value === this.fadeInInput.dataset.h3cCommittedValue) {
      this.fadeInInput.value = String(patch.fade_in ?? 0);
      markCommittedNumberInput(this.fadeInInput);
    }
    if (document.activeElement !== this.fadeOutInput || this.fadeOutInput.value === this.fadeOutInput.dataset.h3cCommittedValue) {
      this.fadeOutInput.value = String(patch.fade_out ?? 0);
      markCommittedNumberInput(this.fadeOutInput);
    }
    this.fadeInInput.disabled = readOnly;
    this.fadeOutInput.disabled = readOnly;

    this.settingsEl.hidden = this.exitFieldEl.hidden && this.settingsAudioSlotEl.hidden
      && this.loosenFieldEl.hidden && this.fadeRowEl.hidden;

    // Group 2 — Render & seed + quiet technical 17f render window note
    const snapped = computeSnappedWindow(editor, boxIndex, patch);
    if (snapped && snapped.snapped_start != null && snapped.snapped_end != null) {
      const sFrames = Math.max(0, snapped.snapped_end - snapped.snapped_start);
      setText(
        this.snappedEl,
        `Range f${patch.in_frame}–f${patch.out_frame} · 17f render window: f${snapped.snapped_start}–f${snapped.snapped_end} (${sFrames}f)`,
      );
      this.snappedEl.hidden = false;
    } else {
      this.snappedEl.hidden = true;
    }

    this.renderWrapEl.hidden = !showRenderControls;
    this.renderWrapEl.classList.toggle('h3cp-group-sep', !this.settingsEl.hidden && !this.renderWrapEl.hidden);
    if (showRenderControls) {
      if (document.activeElement !== this.seedInput) {
        this.seedInput.value = patch.seed != null ? String(patch.seed) : '';
      }
      this.seedInput.disabled = readOnly;
      this.seedModeSelect.value = patch.seed_mode ?? 'fixed';
      this.seedModeSelect.disabled = readOnly;
      this.rollSeedBtn.disabled = readOnly;
      this.takesSelect.disabled = readOnly;
    }

    // --- Tab 3: Takes ---
    this.takesSlotEl.hidden = !showPatchTakes;
    if (showPatchTakes) {
      const panel = this._ensureTakesPanel(editor);
      panel?.renderPatch(box.id, patch.id);
    }
    this._syncTakesTabBadge();

    // Sync tab bar visibility & active tab fallback
    const hasSettingsTab = !this.settingsEl.hidden || !this.renderWrapEl.hidden;
    this.tabButtons.settings.hidden = !hasSettingsTab;
    this.tabButtons.takes.hidden = !showPatchTakes;
    const visibleTabCount = TABS.filter(([key]) => !this.tabButtons[key].hidden).length;
    this.tabsEl.hidden = visibleTabCount < 2;
    this.setTab(this.activeTab, {syncHint: false});

    // D. Sticky Primary Footer Action Bar
    this.renderBtn.hidden = !showRenderControls;
    if (showRenderControls) {
      const label = this._renderButtonLabel(patch, audioSpec, renderCtx);
      setIconLabel(this.renderBtn, label);
    }

    setText(this.noteEl, this.note?.text ?? '');
    this.noteEl.classList.toggle('problem', Boolean(this.note?.problem));
    this.noteEl.hidden = !this.note?.text;
    this._syncRenderBlockedUi(ctx, renderCtx);
  }
}

// --- Milestone 2.1: Audio-Only Patch Modes (`mute`, `duck`, `ai_audio_only`) ---

PatchInspector.registerAudioMode('mute', {
  label: 'Mute',
  kinds: ['audio_patch'],
  usesGpu: false,
  suppressStale: true,
  showAiAssist: false,
  hint: 'Silenced · 20ms cosine ramp · instant (CPU)',
});

PatchInspector.registerAudioMode('duck', {
  label: 'Duck volume',
  kinds: ['audio_patch'],
  usesGpu: false,
  suppressStale: true,
  showAiAssist: false,
  preserveDom: true,
  hint: 'Volume envelope · 20ms cosine ramp · instant (CPU)',
  renderControls(container, renderCtx) {
    const {patch, readOnly} = renderCtx;
    const parseGain = (raw) => {
      if (raw == null || typeof raw === 'boolean' || String(raw).trim() === '') return -12;
      const parsed = Number(raw);
      return Number.isFinite(parsed) ? Math.max(-60, Math.min(12, parsed)) : -12;
    };
    const currentGain = parseGain(patch.gain_db);

    let nodes = container._h3cpNodes;
    if (!nodes) {
      const row = el('div', 'h3cp-duck-row');
      const slider = el('input', 'h3cp-duck-slider');
      Object.assign(slider, {type: 'range', min: '-60', max: '12', step: '0.5', value: String(currentGain)});
      slider.setAttribute('aria-label', 'Duck gain slider');

      const num = el('input', 'h3ct-number h3cp-num');
      Object.assign(num, {type: 'number', min: '-60', max: '12', step: '0.5', value: String(currentGain)});
      num.setAttribute('aria-label', 'Duck gain (dB)');
      markCommittedNumberInput(num);

      const readout = el('span', 'h3cp-duck-readout', model.formatGainDb(currentGain));

      nodes = {ctx: renderCtx, slider, num, readout};
      slider.addEventListener('input', () => {
        const val = parseGain(slider.value);
        if (document.activeElement !== num) num.value = String(val);
        setText(readout, model.formatGainDb(val));
        nodes.ctx.updatePatch({gain_db: val}, {typing: true});
      });
      slider.addEventListener('change', () => {
        const val = parseGain(slider.value);
        slider.value = String(val);
        num.value = String(val);
        markCommittedNumberInput(num);
        setText(readout, model.formatGainDb(val));
        nodes.ctx.updatePatch({gain_db: val}, {typing: false});
      });
      num.addEventListener('change', () => {
        const val = parseGain(num.value);
        slider.value = String(val);
        num.value = String(val);
        setText(readout, model.formatGainDb(val));
        nodes.ctx.updatePatch({gain_db: val}, {typing: false});
        markCommittedNumberInput(num);
      });

      row.append(el('span', 'h3cp-label', 'Gain'), slider, num, readout);
      container.replaceChildren(row);
      container._h3cpNodes = nodes;
    }

    nodes.ctx = renderCtx;
    nodes.slider.disabled = readOnly;
    nodes.num.disabled = readOnly;
    if (document.activeElement !== nodes.slider) nodes.slider.value = String(currentGain);
    if (document.activeElement !== nodes.num || nodes.num.value === nodes.num.dataset.h3cCommittedValue) {
      nodes.num.value = String(currentGain);
      markCommittedNumberInput(nodes.num);
    }
    const displayGain = document.activeElement === nodes.slider ? parseGain(nodes.slider.value) : currentGain;
    setText(nodes.readout, model.formatGainDb(displayGain));
  },
});

PatchInspector.registerAudioMode('ai_audio_only', {
  label: 'Regenerate audio (AI)',
  kinds: ['audio_patch'],
  usesGpu: true,
  suppressStale: false,
  showAiAssist: true,
  preserveDom: true,
  renderButtonLabel: 'Render audio patch',
  hint: 'Re-generates only the soundtrack for this range while keeping video untouched.',
  renderControls(container, {editor, boxIndex, patch}) {
    const context = model.isFresh(editor.state, boxIndex) ? 0 : (editor.host?.context?.() ?? 39);
    const rendered = model.renderedFrames(editor.state, boxIndex);
    const totalTicks = rendered > 0
      ? Math.round((context + rendered + model.droppedFrames(editor.state, boxIndex)) * model.AUDIO_TICKS_PER_SECOND / model.FPS)
      : null;
    const {inTick, outTick} = model.audioTickRange(context, patch.in_frame, patch.out_frame, totalTicks);
    const spanTicks = Math.max(1, outTick - inTick);
    const text = `40 Hz audio ticks: t${inTick}–t${outTick} (${spanTicks} ticks)`;
    let nodes = container._h3cpNodes;
    if (!nodes) {
      const readout = el('p', 'h3cp-ticks-readout', text);
      nodes = {readout};
      container.replaceChildren(readout);
      container._h3cpNodes = nodes;
    } else {
      setText(nodes.readout, text);
    }
  },
});

PatchInspector.registerKindSection('audio_patch', {
  label: 'Audio',
  icon: 'sound',
  showPrompt: true,
  showExitMode: false,
  showLoosenRef: false,
  showFades: false,
  showRenderControls: true,
  showPatchTakes: true,
  showStaleBanner: true,
});

// --- Milestone 2.2: Keyframe-First Surgical Still Fix (`keyframe_chunk`) ---

PatchInspector.registerKindSection('keyframe_chunk', {
  label: 'Fix frame',
  icon: 'image',
  showPrompt: true,
  showExitMode: true,
  showLoosenRef: true,
  showFades: true,
  showRenderControls: true,
  showPatchTakes: true,
  showStaleBanner: true,
  preserveDom: true,
  canRender(patch) {
    const hasGuideImage = guidesOf(patch).some((g) => Boolean(g.image?.filename));
    return hasGuideImage
      ? {ok: true}
      : {ok: false, reason: 'Generate or upload a guide still first'};
  },
  render(container, renderCtx) {
    const {inspector, editor, box, patch, readOnly} = renderCtx;
    const guides = guidesOf(patch);
    const activeGuide = inspector._activeGuide(box.id, patch);
    const k = activeGuide ? activeGuide.frame : guideFrameOf(patch);
    const noteKey = inspector._kfNoteKey(box.id, patch.id, activeGuide?.frame);
    const anchorKey = `${box.id}:${patch.id}:${activeGuide ? activeGuide.frame : 'none'}`;
    const minFrame = patch.in_frame;
    const maxFrame = Math.max(minFrame, patch.out_frame - 1);

    let nodes = container._h3cpNodes;
    if (!nodes) {
      const card = el('div', 'h3cp-card');
      const stepHeading = el('p', 'h3cp-group-title', 'Step 1: Guide frames');

      // 0. Anchor selector strip + Add / Remove anchor controls
      const anchorsWrap = el('div', 'h3cp-kf-anchors');
      const anchorListEl = el('div', 'h3cp-kf-anchor-list');
      anchorListEl.setAttribute('role', 'group');
      anchorListEl.setAttribute('aria-label', 'Keyframe anchors');
      const anchorControlsRow = el('div', 'h3cp-kf-anchor-controls');
      const addAnchorBtn = button('+ Add anchor', 'Add another keyframe anchor inside this patch', () => {
        nodes.ctx.inspector.addGuideAnchor();
      });
      const removeAnchorBtn = button('Remove anchor', 'Remove the selected keyframe anchor', () => {
        nodes.ctx.inspector.removeGuideAnchor();
      });
      anchorControlsRow.append(addAnchorBtn, removeAnchorBtn);
      anchorsWrap.append(anchorListEl, anchorControlsRow);

      // 1. Frame picker + Use playhead
      const head = el('div', 'h3cp-kf-head');
      const guideLabel = el('span', 'h3cp-kf-label');
      const guideInput = el('input', 'h3ct-number h3cp-num');
      Object.assign(guideInput, {type: 'number', step: '1'});
      guideInput.setAttribute('aria-label', 'Guide frame');
      markCommittedNumberInput(guideInput);
      const usePlayheadBtn = button('Use playhead', '', () => nodes.ctx.inspector.setGuideFrameFromPlayhead());
      head.append(guideLabel, guideInput, usePlayheadBtn);

      // 2. Thumbnail preview + Clear
      const thumbSlot = el('div', 'h3cp-kf-thumb-wrap');
      const thumbImg = el('img', 'h3cp-kf-thumb');
      const clearBtn = button('Clear', 'Clear the current guide still', () => {
        const cur = nodes.ctx;
        const curActive = cur.inspector._activeGuide(cur.box.id, cur.patch);
        if (!curActive) return;
        const curNoteKey = cur.inspector._kfNoteKey(cur.box.id, cur.patch.id, curActive.frame);
        cur.inspector._kfNotes.delete(curNoteKey);
        cur.inspector._dismissPatchReceipt(cur.editor, cur.box.id, cur.patch.id, curActive.frame);
        cur.inspector._updateGuideAtFrame(cur.box.id, cur.patch.id, curActive.frame, (entry) => {
          entry.image = null;
        });
      });
      const emptyThumbNote = el('span', 'h3cp-note', 'No guide still yet — fix with AI or upload a still.');

      // 3. Nested still-edit prompt (persisted in timeline state as anchor.retouch_prompt)
      const promptField = el('label', 'h3cp-field');
      const stillPromptEl = el('textarea', 'h3ct-text h3cp-kf-prompt');
      stillPromptEl.rows = 2;
      stillPromptEl.placeholder = 'Describe the still-frame fix for <Picture 1> (defaults to motion prompt if blank)…';
      promptField.append(el('span', 'h3cp-label', 'Still edit prompt'), stillPromptEl);
      bindLabeledControl({
        label: promptField,
        control: stillPromptEl,
      });

      // 4. Clear action row: [Fix with AI] [Upload still] [Download frame]
      const controlsRow = el('div', 'h3cp-kf-actions');
      const fixBtn = button('', '', () => nodes.ctx.inspector.fixStillFrame(), 'h3ct-primary');
      decorateIcon(fixBtn, 'sparkles', 'Fix with AI', {text: true});

      const fileInput = el('input', 'h3cp-kf-file');
      fileInput.type = 'file';
      fileInput.accept = 'image/*';
      fileInput.hidden = true;
      fileInput.setAttribute('aria-label', 'Upload retouched still');

      const uploadBtn = button(
        '',
        'Upload a manually retouched image to use as the guide still',
        () => fileInput.click(),
      );
      decorateIcon(uploadBtn, 'upload', 'Upload still', {text: true});
      uploadBtn.title = 'Upload a manually retouched image to use as the guide still';

      const downloadBtn = button('', '', () => nodes.ctx.inspector.downloadGuideFrame());
      decorateIcon(downloadBtn, 'download', 'Download frame', {text: true});

      controlsRow.append(fixBtn, uploadBtn, downloadBtn, fileInput);

      const genCalloutEl = el('div', 'h3c-socket-callout is-stacked h3cp-kf-gen-callout');
      genCalloutEl.hidden = true;
      const genCalloutBody = el('div', 'h3c-socket-callout-body');
      const genCalloutIcon = el('span', 'h3c-socket-callout-icon', '⚠');
      genCalloutIcon.setAttribute('aria-hidden', 'true');
      const genHintEl = el('p', 'h3c-socket-callout-text h3cp-kf-gen-hint');
      genCalloutBody.append(genCalloutIcon, genHintEl);
      const genCalloutActions = el('div', 'h3c-socket-callout-actions');
      const revealSocketBtn = button(
        OPTIONAL_SOCKET_COPY.still_image.revealLabel,
        OPTIONAL_SOCKET_COPY.still_image.revealTooltip,
        () => nodes.ctx.editor.host?.revealOptionalSocket?.('still_image'),
        'h3ct-primary h3c-socket-reveal-btn',
      );
      const showAllSocketsBtn = button(
        OPTIONAL_SOCKET_COPY.showAllOptionalLabel,
        OPTIONAL_SOCKET_COPY.showSocketsTooltip,
        () => nodes.ctx.editor.host?.revealOptionalSocket?.('still_image', {showAll: true}),
        'h3c-socket-show-all-btn',
      );
      genCalloutActions.append(revealSocketBtn, showAllSocketsBtn);
      genCalloutEl.append(genCalloutBody, genCalloutActions);

      const statusNoteEl = el('p', 'h3cp-note');
      statusNoteEl.setAttribute('role', 'status');
      statusNoteEl.hidden = true;
      const statusRevealBtn = button(
        OPTIONAL_SOCKET_COPY.still_image.revealLabel,
        OPTIONAL_SOCKET_COPY.still_image.revealTooltip,
        () => nodes.ctx.editor.host?.revealOptionalSocket?.('still_image'),
        'h3ct-primary h3c-socket-reveal-btn',
      );
      statusRevealBtn.hidden = true;

      nodes = {
        ctx: renderCtx,
        anchorListEl,
        addAnchorBtn,
        removeAnchorBtn,
        anchorsKey: null,
        renderedAnchorKey: null,
        guideLabel,
        guideInput,
        usePlayheadBtn,
        thumbSlot,
        thumbImg,
        clearBtn,
        emptyThumbNote,
        hasImage: null,
        downloadBtn,
        stillPromptEl,
        fixBtn,
        fileInput,
        uploadBtn,
        genCalloutEl,
        genCalloutActions,
        revealSocketBtn,
        showAllSocketsBtn,
        genHintEl,
        statusNoteEl,
        statusRevealBtn,
      };

      guideInput.addEventListener('change', () => {
        const cur = nodes.ctx;
        const curActive = cur.inspector._activeGuide(cur.box.id, cur.patch);
        if (!curActive) return;
        const lo = cur.patch.in_frame;
        const hi = Math.max(lo, cur.patch.out_frame - 1);
        const raw = String(guideInput.value ?? '').trim();
        const parsed = raw === '' ? lo : Math.round(Number(raw));
        const clamped = Number.isFinite(parsed) ? Math.max(lo, Math.min(hi, parsed)) : lo;
        const curNoteKey = cur.inspector._kfNoteKey(cur.box.id, cur.patch.id, curActive.frame);
        const curGuides = guidesOf(cur.patch);
        if (clamped !== curActive.frame && curGuides.some((g) => g.frame === clamped)) {
          guideInput.value = String(curActive.frame);
          cur.inspector._kfNotes.set(curNoteKey, {text: `Anchor already exists at frame f${clamped}.`, problem: true});
          cur.inspector.render();
          return;
        }
        guideInput.value = String(clamped);
        cur.inspector._kfNotes.delete(curNoteKey);
        cur.inspector._dismissPatchReceipt(cur.editor, cur.box.id, cur.patch.id, curActive.frame);
        cur.inspector._selectedGuideFrames.set(`${cur.box.id}:${cur.patch.id}`, clamped);
        cur.inspector._updateGuideAtFrame(cur.box.id, cur.patch.id, curActive.frame, (entry) => {
          entry.frame = clamped;
        });
        markCommittedNumberInput(guideInput);
      });

      stillPromptEl.addEventListener('input', () => {
        const cur = nodes.ctx;
        const curActive = cur.inspector._activeGuide(cur.box.id, cur.patch);
        if (!curActive) return;
        const nextVal = stillPromptEl.value;
        cur.inspector._updateGuideAtFrame(cur.box.id, cur.patch.id, curActive.frame, (entry) => {
          entry.retouch_prompt = nextVal;
        }, { typing: true });
      });

      fileInput.addEventListener('change', () => {
        const chosen = fileInput.files?.[0];
        if (chosen) nodes.ctx.inspector.uploadRetouchedStill(chosen);
        fileInput.value = '';
      });

      card.append(stepHeading, anchorsWrap, head, thumbSlot, promptField, controlsRow, genCalloutEl, statusNoteEl, statusRevealBtn);
      container.replaceChildren(card);
      container._h3cpNodes = nodes;
    }

    nodes.ctx = renderCtx;
    const anchorSwitched = nodes.renderedAnchorKey !== anchorKey;
    nodes.renderedAnchorKey = anchorKey;

    // 0. Update Anchor selector strip + Add / Remove anchor buttons
    const anchorsKey = `${box.id}:${patch.id}:${activeGuide?.frame ?? 'none'}:${readOnly ? 1 : 0}:${guides.map((g) => `${g.frame}:${g.image?.filename ? 1 : 0}`).join(',')}`;
    if (nodes.anchorsKey !== anchorsKey) {
      nodes.anchorsKey = anchorsKey;
      nodes.anchorListEl.replaceChildren(...guides.map((g) => {
        const isSelected = activeGuide?.frame === g.frame;
        const hasImg = Boolean(g.image?.filename);
        const chip = button(
          `f${g.frame}`,
          hasImg ? `Select anchor at frame f${g.frame} (guide still attached)` : `Select anchor at frame f${g.frame}`,
          () => nodes.ctx.inspector.selectGuideFrame(g.frame),
          `h3cp-kf-anchor-chip${hasImg ? ' has-image' : ''}`,
        );
        chip.dataset.guideFrame = String(g.frame);
        chip.setAttribute('aria-pressed', String(isSelected));
        return chip;
      }));
    }
    const canAddMore = nextAvailableGuideFrame(patch) != null;
    nodes.addAnchorBtn.disabled = readOnly || inspector._kfBusy || !canAddMore;
    nodes.removeAnchorBtn.disabled = readOnly || inspector._kfBusy || guides.length <= 1;

    // 1. Update Guide Frame controls
    setText(nodes.guideLabel, activeGuide ? `Guide frame: f${k}` : 'Guide frame: none');
    nodes.guideInput.min = String(minFrame);
    nodes.guideInput.max = String(maxFrame);
    if (anchorSwitched || document.activeElement !== nodes.guideInput || nodes.guideInput.value === nodes.guideInput.dataset.h3cCommittedValue) {
      nodes.guideInput.value = activeGuide ? String(k) : '';
      markCommittedNumberInput(nodes.guideInput);
    }
    nodes.guideInput.disabled = readOnly || !activeGuide;
    nodes.usePlayheadBtn.title = `Set guide frame to the current playhead frame (clamped to f${minFrame}–f${maxFrame})`;
    nodes.usePlayheadBtn.disabled = readOnly || !activeGuide;

    // 2. Update thumbnail preview + Clear + Download frame
    const hasImage = Boolean(activeGuide?.image?.filename);
    if (nodes.hasImage !== hasImage) {
      nodes.hasImage = hasImage;
      if (hasImage) nodes.thumbSlot.replaceChildren(nodes.thumbImg, nodes.clearBtn);
      else nodes.thumbSlot.replaceChildren(nodes.emptyThumbNote);
    }
    if (hasImage) {
      const nextSrc = editor.host?.viewUrl?.(activeGuide.image) ?? defaultViewUrl(activeGuide.image);
      if (nodes.thumbImg.getAttribute('src') !== nextSrc) {
        nodes.thumbImg.src = nextSrc;
        if (nodes.thumbImg.getAttribute('src') !== nextSrc) nodes.thumbImg.setAttribute('src', nextSrc);
      }
      nodes.thumbImg.alt = `Guide frame f${k}`;
      nodes.clearBtn.disabled = readOnly || inspector._kfBusy;
    }
    nodes.downloadBtn.title = `Extract frame f${k} from the active clip take and download as PNG`;
    nodes.downloadBtn.disabled = inspector._kfBusy || !activeGuide;

    // 3. Update Still edit prompt + Fix with AI + Upload controls
    if (anchorSwitched || document.activeElement !== nodes.stillPromptEl) {
      nodes.stillPromptEl.value = activeGuide?.retouch_prompt ?? '';
    }
    nodes.stillPromptEl.disabled = readOnly || inspector._kfBusy || !activeGuide;

    const genStatus = inspector._stillGeneratorStatus(editor, box.id, patch.id);
    nodes.fixBtn.title = genStatus.available
      ? `Extract frame f${k} and generate a fixed guide still via ${genStatus.label || 'still generator'}`
      : genStatus.reason;
    nodes.fixBtn.disabled = readOnly || inspector._kfBusy || !activeGuide || !genStatus.available;
    nodes.fileInput.disabled = readOnly || inspector._kfBusy || !activeGuide;
    nodes.uploadBtn.disabled = readOnly || inspector._kfBusy || !activeGuide;

    const showGenHint = Boolean(!genStatus.available && genStatus.reason);
    const canRevealStill = typeof editor?.host?.revealOptionalSocket === 'function';
    const showGenReveal = Boolean(showGenHint && genStatus.missingSocket && canRevealStill);
    setText(nodes.genHintEl, showGenHint ? genStatus.reason : '');
    nodes.genCalloutEl.hidden = !showGenHint;
    nodes.genCalloutActions.hidden = !showGenReveal;
    nodes.revealSocketBtn.hidden = !showGenReveal;
    nodes.showAllSocketsBtn.hidden = !showGenReveal;

    // 4. Live status note (supersedes queued _kfNotes when async receipt transitions to complete/failed/cancelled)
    let statusText = '';
    let statusProblem = false;
    const kfNote = inspector._kfNotes.get(noteKey);
    if (kfNote?.fromReceipt) {
      const tracked = inspector._patchStillReceiptById(editor, box.id, patch.id, kfNote.promptId, activeGuide?.frame);
      if (tracked?.state === 'complete') {
        const readyFrame = tracked.target?.frame ?? kfNote.frame ?? k;
        const readyNote = {text: `Guide still ready for f${readyFrame}.`, problem: false};
        inspector._kfNotes.set(noteKey, readyNote);
        statusText = readyNote.text;
        statusProblem = false;
      } else if (tracked?.state === 'failed' || tracked?.state === 'cancelled') {
        const errNote = {
          text: tracked.error ? formatUserError(tracked.error, `Still generation ${tracked.state}.`) : `Still generation ${tracked.state}.`,
          problem: true,
        };
        inspector._kfNotes.set(noteKey, errNote);
        statusText = errNote.text;
        statusProblem = true;
      } else if (tracked) {
        if (tracked.error) {
          statusText = formatUserError(tracked.error, 'Still generation failed. Try again.');
          statusProblem = true;
        } else {
          statusText = `Still generation ${tracked.state} — will attach automatically when complete.`;
          statusProblem = false;
        }
      } else if (kfNote.text) {
        statusText = kfNote.text;
        statusProblem = Boolean(kfNote.problem);
      }
    } else if (kfNote?.text) {
      statusText = kfNote.text;
      statusProblem = Boolean(kfNote.problem);
    } else if (activeGuide) {
      const pendingReceipt = inspector._pendingPatchStillReceipt(editor, box.id, patch.id, activeGuide.frame);
      const dismissedId = inspector._kfDismissedReceipts.get(noteKey);
      if (pendingReceipt && pendingReceipt.state !== 'complete'
          && (!pendingReceipt.prompt_id || pendingReceipt.prompt_id !== dismissedId)) {
        const isErr = pendingReceipt.state === 'failed' || pendingReceipt.state === 'cancelled' || Boolean(pendingReceipt.error);
        statusText = isErr
          ? (pendingReceipt.error
            ? formatUserError(pendingReceipt.error, `Still generation ${pendingReceipt.state}.`)
            : `Still generation ${pendingReceipt.state}.`)
          : `Still generation ${pendingReceipt.state} — will attach automatically when complete.`;
        statusProblem = isErr;
      }
    }
    setText(nodes.statusNoteEl, statusText);
    nodes.statusNoteEl.classList.toggle('problem', statusProblem);
    nodes.statusNoteEl.hidden = !statusText;
    const statusMissingSocket = statusProblem
      ? (kfNote?.missingSocket || missingSocketFromError(statusText))
      : null;
    nodes.statusRevealBtn.hidden = !(statusMissingSocket && canRevealStill && !showGenReveal);
  },
});
