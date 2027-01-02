// The Box page's Join Bridge panel into the selected cut clip: unified support for In-Place Replace (0s) (`edit`),
// FLF2VA Insert (`flf2va`), and Latent Insert (`insert`), plus read-only migration for legacy `replace` records.
// Plain DOM without ComfyUI imports; the editor's host queues the run, and Play asks the Studio to show a take or join.
import * as model from './h3c_timeline_model.mjs?v=534d21081bc4';
import * as tracks from './h3c_tracks.mjs?v=9ff01949afc2';
import {decorateIcon} from './h3c_icons.mjs?v=16b364896c84';
import {CameraPickerModal} from './h3c_camera_picker.mjs?v=171c1ed2ab49';
import {SeamInspectorModal, canInspectSeam} from './h3c_seam_inspector.mjs?v=ea835d258a3d';
import {setText} from './h3c_dom.mjs?v=59dbfd6fe908';
import {markCommittedNumberInput} from './h3c_history.mjs?v=1a2630e754ae';
import {BRIDGE_COPY, BRIDGE_MODE_LABELS} from './h3c_copy.mjs?v=57ebc74834cd';

const STYLE_ID = 'h3cb-style';
const CSS = `
.h3cb-wrap { display: flex; flex-direction: column; gap: 4px; }
.h3cb-wrap[hidden], .h3cb-wrap [hidden] { display: none !important; }
.h3cb-root { display: flex; flex-direction: column; gap: 7px; padding: 8px 9px; min-width: 0;
  background: rgba(0,0,0,.14); border: 1px solid #465066; border-radius: 6px; }
.h3cb-root.problem { border-color: #e0605a; }
.h3cb-head, .h3cb-row, .h3cb-badges, .h3cb-prompt-head, .h3cb-pills { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; min-width: 0; }
.h3cb-title { margin-right: auto; font-weight: 600; }
.h3cb-prompt-head .h3ct-label { margin-right: auto; }
.h3cb-badge { font-size: 11px; padding: 1px 7px; border-radius: 999px; border: 1px solid #5a6782; background: rgba(90,103,130,.2); color: #dce3f0; }
.h3cb-badge.warn { border-color: #c49a3a; background: rgba(196,154,58,.18); color: #f6d586; }
.h3cb-badge.stale { border-color: #e0605a; background: rgba(224,96,90,.18); color: #ffb3ad; }
.h3cb-badge.muted { border-color: #6b768c; background: rgba(107,118,140,.22); color: #c7d0e0; }
.h3cb-prompt { display: flex; flex-direction: column; gap: 4px; }
.h3cb-state { color: #c7cdd8; overflow-wrap: anywhere; font-size: 12px; }
.h3cb-state.problem, .h3cb-list .problem { color: #ff8a80; }
.h3cb-list { display: flex; flex-direction: column; gap: 3px; margin: 0; padding: 0; list-style: none; }
.h3cb-list li { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; overflow-wrap: anywhere; }
.h3cb-note { color: #f0c674; }
.h3cb-migration { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
  padding: 6px 8px; border-radius: 5px; border: 1px solid #8a6d3b; background: rgba(196,154,58,.14); color: #f6d586; font-size: 12px; }
.h3cb-split-wrap { display: flex; align-items: center; gap: 8px; flex: 1 1 200px; min-width: 140px; }
.h3cb-slider { flex: 1 1 120px; min-width: 90px; accent-color: var(--h3b-accent); cursor: pointer; }
.h3cb-cam-pill { font-size: 12px; padding: 2px 8px; border-radius: 4px; border: 1px solid #486492; background: rgba(35,48,70,.75); color: #e6f0ff; }
.h3cb-cam-pill.muted { border-color: #3a4252; background: rgba(255,255,255,.04); color: #9aa6b8; }
.h3cb-pill-btn { padding: 3px 9px; border-radius: 999px; border: 1px solid #3c4558; background: #1c212c; color: #c3cddc; font: 12px/1.3 inherit; cursor: pointer; }
.h3cb-pill-btn:hover:not(:disabled) { border-color: #617396; color: #f3f7ff; }
.h3cb-pill-btn[aria-pressed="true"] { background: #263c5e; border-color: #6ea5ff; color: #f3f8ff; }
.h3cb-bypass[aria-pressed="true"] { background: #3b2d18; border-color: #d9a04a; color: #f6e3bf; }
@media (max-width:600px) {
  .h3cb-wrap, .h3cb-root, .h3cb-prompt { min-width: 0; }
  .h3cb-head, .h3cb-row, .h3cb-fields, .h3cb-actions, .h3cb-split-wrap, .h3cb-cand-foot, .h3cb-badges, .h3cb-pills, .h3cb-prompt-head, .h3cb-migration {
    display: flex; flex-wrap: wrap; min-width: 0; max-width: 100%;
  }
  .h3cb-title { flex: 1 1 100%; min-width: 0; }
  .h3cb-split-wrap { flex: 1 1 100%; min-width: 0; }
  .h3cb-slider { flex: 1 1 100%; min-width: 0; width: 100%; }
  .h3cb-root .h3ct-field, .h3cx-inspector .h3cb-root .h3ct-field { flex: 1 1 100%; flex-wrap: wrap; min-width: 0; }
  .h3cb-root .h3ct-field > .h3ct-label, .h3cx-inspector .h3cb-root .h3ct-field > .h3ct-label { flex: 0 1 auto; min-width: 0; }
  .h3cb-root input:not([type="checkbox"]), .h3cb-root select, .h3cb-root textarea { min-width: 0; max-width: 100%; }
  .h3cb-badge, .h3cb-cam-pill { max-width: 100%; overflow-wrap: break-word; }
  .h3cb-cand-vid, .h3cb-root video { max-width: 100%; height: auto; }
}
`;

export const BRIDGE_QUICK_MOVEMENT_IDS = [
  'move-whip-pan',
  'move-push-pull',
  'move-push-past',
  'move-lateral-reveal',
  'move-side-track',
  'move-orbit-360',
  'move-crane',
  'move-handheld',
];

export const SEAM_MODE_OPTIONS = [
  { value: 'auto', label: 'Auto (H3)', title: 'Let MiniMax-H3 resolve the transition naturally between both anchor frames' },
  { value: 'motion_blur', label: 'Motion blur', title: BRIDGE_COPY.motionBlurTooltip },
  { value: 'rack_focus', label: 'Rack focus', title: 'Brief soft optical defocus through the midpoint, then sharpen onto Clip B' },
  { value: 'foreground_pass', label: 'Foreground pass', title: 'Pass briefly behind a foreground silhouette or edge to motivate a clean wipe' },
];

export const AUDIO_MODE_OPTIONS = [
  { value: 'keep_original', label: 'Keep original audio', title: 'Pins original or locked audio during sampling and plays lossless original audio on export' },
  { value: 'regenerate', label: 'Regenerate audio', title: 'Generates fresh transition audio trimmed to the edit span with 20 ms outer crossfades' },
];

const WAIT = "Wait for the Timeline's status to catch up with the last edit.";
const WAITING = "Waiting for the Timeline's status.";
const RENDER = 'Render only this bridge with its saved seed, keeping both clips';
const CANDIDATE = 'Render a candidate for the confirmed region with the saved seed. It is kept beside the clips and '
  + 'plays only once you select it';
const ORIGINAL = ' The full video plays the original cut.';
const EXPERIMENTAL = 'Experimental: replacement joins are not yet validated with real generations. Watch both joins '
  + 'and the dialogue against the recording before selecting a candidate.';
const LOCKED = 'A locked recording keeps its place, so use In-Place Replace (0s) instead of adding time';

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

function field(label, ...controls) {
  const node = el('label', 'h3ct-field');
  node.append(el('span', 'h3ct-label', label), ...controls);
  return node;
}

function injectStyle() {
  if (document.getElementById(STYLE_ID)) return;
  const style = el('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

const sentence = (note) => `${note.charAt(0).toUpperCase()}${note.slice(1)}.`;
const clock = (frames) => (frames / model.FPS).toFixed(2);
const span = (start, end) => `${clock(start)}–${clock(end)} s`;

export function formatBridgeCamera(camera) {
  if (!camera || !String(camera.movement ?? '').trim()) return '';
  const cap = (s) => s ? `${s.charAt(0).toUpperCase()}${s.slice(1)}` : '';
  const primary = String(camera.movement).trim();
  const secondary = String(camera.secondary_movement ?? '').trim();
  const parts = [secondary ? `${primary} + ${secondary}` : primary];
  if (camera.speed) parts.push(cap(String(camera.speed).trim()));
  if (camera.amplitude) parts.push(cap(String(camera.amplitude).trim()));
  return parts.join(' · ');
}

// The legacy replacement panel's state line for its status `item`; `problem` is the editor's own reason, first.
export function replacementLine(item, problem = '') {
  if (problem) return {text: problem, problem: true};
  if (!item) return {text: WAITING, problem: false};
  if (item.status === 'unavailable') return {text: sentence(item.note), problem: true};
  const lost = item.selection === 'stale' ? ' The selected candidate is stale, so the full video plays the original cut.'
    : item.selection === 'missing' ? " The selected candidate's file is missing, so the full video plays the original cut." : '';
  if (['problem', 'waiting', 'review'].includes(item.status)) {
    return {text: sentence(item.note) + (lost || ORIGINAL), problem: item.status === 'problem' || !!lost};
  }
  if (item.status === 'done') {
    if (item.plays) return {text: 'The selected candidate plays in the full video in place of the original cut.', problem: false};
    if (lost) return {text: lost.trim(), problem: true};
    return {text: 'Review the candidates, then select one or keep the original cut.', problem: false};
  }
  if (item.plays) {
    return {text: 'The selected candidate plays in the full video; its prompt or seed changed since, so render a new '
      + 'candidate to compare.', problem: false};
  }
  return {text: 'Region confirmed: render a candidate.' + (lost || ORIGINAL), problem: !!lost};
}

// The panel's state line for the bridge's status `item`, undefined until the status catches up. `problem` is the
// editor's own reason the bridge can't render, and comes first.
export function bridgeLine(item, problem = '', bridge = null) {
  if (item?.mode === 'replace' || model.isReplacement(bridge)) return replacementLine(item, problem);
  if (problem) return {text: problem, problem: true};
  if (bridge?.bypass === true) {
    return {text: 'Bypassed — the full video plays the original cut (saved bridge take is kept).', problem: false};
  }
  if (!item) return {text: WAITING, problem: false};
  if (item.status === 'problem') return {text: sentence(item.note), problem: true};
  if (item.status === 'done') {
    const frames = item.video?.frames ?? (model.isEditBridge(bridge) ? (bridge.left + bridge.right) : bridge?.frames);
    if (item.mode === 'edit' || model.isEditBridge(bridge)) {
      return {text: `Rendered, replaces ${frames} frames in place (total time +0.00 s).`, problem: false};
    }
    return {text: `Rendered, ${frames} frames.`, problem: false};
  }
  if (item.status === 'waiting') return {text: sentence(item.note), problem: false};
  if (item.note) return {text: `Needs a render: ${item.note}.`, problem: false};
  if (item.mode === 'edit' || model.isEditBridge(bridge)) {
    const left = bridge?.left ?? item.left ?? 14;
    const right = bridge?.right ?? item.right ?? 15;
    return {text: `Ready — replaces ${left}f before cut + ${right}f after cut (total time +0.00 s).`, problem: false};
  }
  return {text: 'Plays as a cut until it renders.', problem: false};
}

// The region a legacy replacement into box `index` covers (status `region`), in each box's own frames.
export function regionText(region, index) {
  const parts = [];
  if (region.left) parts.push(`clip ${index} frames ${region.before[1]}–${region.before[2] - 1}`);
  if (region.right) parts.push(`clip ${index + 1} frames ${region.after[1]}–${region.after[2] - 1}`);
  return `Replaces ${parts.join(' and ')}: ${region.frames} frames (${clock(region.frames)} s) from ${clock(region.start)} s `
    + `to ${clock(region.end)} s. The video keeps its length and every recording stays in place.`;
}

// The frames before the cut that `options` ([[N, [left…]]]) allows for a replacement of `frames`, as ranges.
export function allowedRanges(options, frames) {
  const lefts = (options ?? []).find(([length]) => length === frames)?.[1] ?? [];
  const ranges = [];
  for (const left of lefts) {
    const last = ranges.at(-1);
    if (last && left === last[1] + 1) last[1] = left;
    else ranges.push([left, left]);
  }
  return ranges.map(([low, high]) => low === high ? String(low) : `${low}–${high}`).join(', ');
}

// One item of status `protected`; `number` is the box number an observed mark belongs to.
export function protectionLine(mark, number) {
  if (mark.kind === 'changed') return `@${mark.slot} has a different file than cue ${mark.id} was written for`;
  if (mark.kind === 'observed') {
    return `Protected footage: ${mark.label} ${span(mark.start, mark.end)}`
      + (mark.current === false ? ` · marked on an earlier take of clip ${number}` : '');
  }
  const how = {on_screen: 'speaks on screen', voiceover: 'speaks off screen', unknown: 'speaks (portrayal unknown)'}[mark.kind];
  return `${mark.speaker} ${how} ${span(mark.start, mark.end)}: “${mark.text}”`
    + (mark.kind === 'voiceover' ? ' · may continue over the replacement' : '') + (mark.checked ? '' : ' · not checked');
}

export function candidateLine(candidate, number, selected) {
  const state = candidate.state === 'stale' ? ' · stale: its region, takes or settings changed'
    : candidate.state === 'missing' ? ' · file missing' : candidate.recipe ? '' : ' · earlier prompt or seed';
  return `Candidate ${number} · seed ${candidate.seed} · ${candidate.frames} frames${selected ? ' · selected' : ''}${state}`;
}

function hasEditedBox(state, index) {
  const box = state?.boxes?.[index];
  if (!box) return false;
  const rendered = model.playedFrames(box.frames, box.exact, model.isFresh(state, index));
  if (Number.isInteger(box.trim_in) && box.trim_in > 0) return true;
  if (Number.isInteger(box.trim_out) && box.trim_out < rendered) return true;
  if (box.source_take || box.freeze || model.isClipRetimed(box)) return true;
  if ((box.patches ?? []).some((patch) => !patch?.bypass)) return true;
  if (box.layers?.length) return true;
  return model.droppedFrames(state, index) > 0;
}

// Badges shown on an active Join Bridge (edited edges, stale edges, bypassed, dialogue warnings).
export function bridgeBadges(state, index, item, bridge = null) {
  const badges = [];
  const before = tracks.enabled(state) ? tracks.previousIndex(state, index) : index > 0 ? index - 1 : null;
  const edited = Boolean(item?.edited_edges) || (before !== null && hasEditedBox(state, before)) || hasEditedBox(state, index);
  if (edited) {
    badges.push({
      kind: 'edited',
      text: 'Trimmed / patched footage',
      title: 'This bridge uses footage from a trimmed, patched, exact-length, or layered clip edge',
    });
  }
  const stale = Boolean(item?.edge_stale) || (item?.status !== 'done' && /edge changed/i.test(item?.note ?? ''));
  if (stale) {
    badges.push({
      kind: 'stale',
      text: 'Edge stale · re-render',
      title: item?.note ? sentence(item.note) : 'An adjacent clip edge changed since this bridge was rendered',
    });
  }
  if (bridge?.bypass === true) {
    badges.push({
      kind: 'bypassed',
      text: 'Bypassed',
      title: 'Original hard cut plays in the full video; saved bridge take stays on disk',
    });
  }
  for (const warn of item?.dialogue_warnings ?? []) {
    if (!warn?.message) continue;
    badges.push({
      kind: 'dialogue',
      text: warn.message,
      title: warn.message,
    });
  }
  return badges;
}

function timeInput(label) {
  const input = el('input', 'h3ct-number');
  input.type = 'number'; input.min = '0'; input.step = '0.01';
  input.setAttribute('aria-label', label);
  return input;
}

export class BridgePanel {
  // editor: the Timeline editor, whose queueBridge() renders the selected box's bridge.
  constructor(editor) {
    injectStyle();
    this.editor = editor;
    this.drafting = false;
    this.draftNoteBoxId = null;
    this.cameraPicker = null;
    this.seamInspector = null;
    this._customLengthOpen = false;
    this._lengthMode = null;

    // Empty-state creation buttons
    this.editButton = button(BRIDGE_MODE_LABELS.edit, '', () => this.add('edit'));
    this.flf2vaButton = button(BRIDGE_MODE_LABELS.flf2va, '', () => this.add('flf2va'));
    this.insertButton = button(BRIDGE_MODE_LABELS.insert, '', () => this.add('insert'));
    this.replaceButton = button('Replace around the cut', '', () => this.add('replace'));
    this.fieldInspectSeamButton = button('Inspect A/B seam', '', () => this.openSeamInspector());
    this.field = el('div', 'h3ct-field');
    this.field.append(
      el('span', 'h3ct-label', 'Bridge'),
      this.editButton,
      this.flf2vaButton,
      this.insertButton,
      this.replaceButton,
      this.fieldInspectSeamButton,
    );
    this.hint = el('p', 'h3ct-hint');

    // Panel header
    this.titleEl = el('span', 'h3cb-title');
    this.modeSelect = el('select', 'h3ct-select');
    this.modeSelect.setAttribute('aria-label', 'Bridge mode');
    for (const [value, label] of [
      ['edit', BRIDGE_MODE_LABELS.edit],
      ['flf2va', BRIDGE_MODE_LABELS.flf2va],
      ['insert', BRIDGE_MODE_LABELS.insert],
      ['replace', BRIDGE_MODE_LABELS.replace],
    ]) {
      const option = el('option', null, label);
      option.value = value;
      this.modeSelect.append(option);
    }
    this.modeSelect.addEventListener('change', () => {
      if (!this._guardTrackLock()) return;
      this._customLengthOpen = false;
      model.setBridgeMode(editor.state, editor.selected, this.modeSelect.value);
      editor.commit();
    });
    this.bypassButton = button('Bypass', 'Toggle A/B bypass without deleting rendered bridge take', () => this.edit((bridge) => {
      if (bridge.bypass === true) delete bridge.bypass;
      else bridge.bypass = true;
    }), 'h3cb-bypass');
    this.bypassButton.setAttribute('aria-pressed', 'false');
    this.renderButton = button('Render bridge', RENDER, () => editor.queueBridge(), 'h3ct-primary');
    this.playButton = button('Play', '', () => this.root.dispatchEvent(new CustomEvent('h3c-play-bridge',
      {bubbles: true, detail: {box: editor.box().id, autoplay: true}})));
    this.playJoinButton = button('Play join', 'Play across this cut in the full video', () => {
      const region = editor.joinPreviewRegion?.();
      if (region) this.root.dispatchEvent(new CustomEvent('h3c-play-region', {bubbles: true, detail: region}));
    });
    this.inspectSeamButton = button('Inspect A/B seam', BRIDGE_COPY.inspectSeamTooltip,
      () => this.openSeamInspector());
    this.removeButton = button('Remove bridge', 'Take the bridge out, so the join plays as a cut', () => {
      if (!this._guardTrackLock()) return;
      model.removeBridge(editor.state, editor.selected);
      editor.commit();
    });
    const head = el('div', 'h3cb-head');
    head.append(this.titleEl, this.modeSelect, this.bypassButton, this.renderButton, this.playButton, this.playJoinButton, this.inspectSeamButton, this.removeButton);

    // Legacy `replace` migration notice
    this.migrationEl = el('div', 'h3cb-migration');
    this.migrationEl.hidden = true;
    const migrateBtn = button(
      `Switch to ${BRIDGE_MODE_LABELS.edit}`,
      BRIDGE_COPY.migrateTooltip,
      () => {
        if (!this._guardTrackLock()) return;
        model.setBridgeMode(editor.state, editor.selected, 'edit');
        editor.commit();
      },
      'h3ct-primary',
    );
    this.migrateButton = migrateBtn;
    this.migrationEl.append(
      el('span', null, BRIDGE_COPY.migrateNotice),
      migrateBtn,
    );

    this.badgesEl = el('div', 'h3cb-badges');
    this.badgesEl.hidden = true;

    // Length, custom length, Before/After split + slider, Seed
    this.lengthSelect = el('select', 'h3ct-select');
    this.lengthSelect.setAttribute('aria-label', 'Bridge length');
    this.lengthSelect.addEventListener('change', () => {
      if (this.lengthSelect.value === 'custom') {
        this._customLengthOpen = true;
        this.render();
        return;
      }
      this._customLengthOpen = false;
      const frames = Number(this.lengthSelect.value);
      this.edit((bridge) => {
        if (model.isEditBridge(bridge)) {
          const prevTotal = (Number(bridge.left) || 1) + (Number(bridge.right) || 1);
          const nextLeft = Math.round((Number(bridge.left) || Math.floor(frames / 2)) * frames / prevTotal);
          model.setEditCoverage(bridge, frames, nextLeft);
        } else if (model.isReplacement(bridge)) {
          model.setCoverage(bridge, frames, Math.round(bridge.left * frames / (bridge.left + bridge.right)));
        } else {
          bridge.frames = frames;
        }
      });
    });

    this.customLengthInput = el('input', 'h3ct-number');
    this.customLengthInput.type = 'number';
    this.customLengthInput.min = String(model.BRIDGE_MIN_FRAMES);
    this.customLengthInput.max = String(model.BRIDGE_MAX_FRAMES);
    this.customLengthInput.step = '1';
    this.customLengthInput.setAttribute('aria-label', 'Custom bridge frames');
    this.customLengthInput.hidden = true;
    this.customLengthInput.addEventListener('change', () => this.edit((bridge) => {
      const fallback = model.isEditBridge(bridge) ? 29 : 37;
      const frames = Math.max(model.BRIDGE_MIN_FRAMES, Math.min(model.BRIDGE_MAX_FRAMES, Math.round(Number(this.customLengthInput.value) || fallback)));
      if (model.isEditBridge(bridge)) {
        const prevTotal = (Number(bridge.left) || 1) + (Number(bridge.right) || 1);
        model.setEditCoverage(bridge, frames, Math.round((Number(bridge.left) || Math.floor(frames / 2)) * frames / prevTotal));
      } else if (model.isFlf2vaBridge(bridge)) {
        bridge.frames = frames;
      }
    }));

    this.leftInput = el('input', 'h3ct-number');
    this.leftInput.type = 'number';
    this.leftInput.min = '1';
    this.leftInput.step = '1';
    this.leftInput.setAttribute('aria-label', 'Frames replaced before the cut');
    this.leftInput.addEventListener('change', () => this.edit((bridge) => {
      if (model.isEditBridge(bridge)) {
        model.setEditCoverage(bridge, (Number(bridge.left) || 1) + (Number(bridge.right) || 1), Number(this.leftInput.value));
      } else {
        model.setCoverage(bridge, bridge.left + bridge.right, Number(this.leftInput.value));
      }
    }));
    this.rightEl = el('span', 'h3ct-hint');
    this.leftField = field('Before cut', this.leftInput, this.rightEl);
    this.leftField.title = 'How many of the replaced frames come from the end of the clip before the cut; the rest come from the start of this clip';

    this.splitSlider = el('input', 'h3cb-slider');
    this.splitSlider.type = 'range';
    this.splitSlider.min = '1';
    this.splitSlider.max = '36';
    this.splitSlider.step = '1';
    this.splitSlider.setAttribute('aria-label', 'Split frames before and after cut');
    this.splitSlider.addEventListener('input', () => this.edit((bridge) => {
      if (!model.isEditBridge(bridge)) return;
      model.setEditCoverage(bridge, (Number(bridge.left) || 1) + (Number(bridge.right) || 1), Number(this.splitSlider.value));
    }));
    this.splitWrap = el('div', 'h3cb-split-wrap');
    this.splitWrap.append(this.leftField, this.splitSlider);

    this.suggestButton = button('Use suggested', '', () => this.edit((bridge) => {
      const [frames, left] = this.item()?.proposal ?? [];
      if (frames != null) model.setCoverage(bridge, frames, left);
    }));

    this.seedInput = el('input', 'h3ct-number');
    this.seedInput.type = 'number';
    this.seedInput.min = '0';
    this.seedInput.step = '1';
    this.seedInput.placeholder = 'auto';
    this.seedInput.setAttribute('aria-label', 'Bridge seed');
    this.seedInput.addEventListener('change', () => this.edit((bridge) => {
      const seed = Number(this.seedInput.value);
      if (this.seedInput.value !== '' && Number.isSafeInteger(seed) && seed >= 0) bridge.seed = seed;
      else delete bridge.seed;
    }));
    const roll = decorateIcon(button('', '', () => this.edit((bridge) => { bridge.seed = model.newSeed(); })),
      'shuffle', 'Choose a new seed for the next render');
    this.rollButton = roll;
    const row = el('div', 'h3cb-row');
    row.append(
      field('Length', this.lengthSelect, this.customLengthInput),
      this.splitWrap,
      this.suggestButton,
      field('Seed', this.seedInput, roll),
    );

    // Camera move selector row (movement-only CameraPickerModal)
    this.cameraSummaryEl = el('span', 'h3cb-cam-pill muted', 'None (optional)');
    this.cameraPickButton = button('Pick move…', 'Open the visual camera movement picker', () => this.openCameraPicker());
    decorateIcon(this.cameraPickButton, 'motion', 'Pick move…', {text: true});
    this.cameraClearButton = button('Clear', 'Clear selected camera movement', () => this.edit((bridge) => {
      delete bridge.camera;
    }));
    this.cameraClearButton.hidden = true;
    this.cameraRow = el('div', 'h3cb-row');
    this.cameraRow.append(el('span', 'h3ct-label', 'Camera move'), this.cameraSummaryEl, this.cameraPickButton, this.cameraClearButton);

    // Seam cues row (`flf2va` and `edit`)
    this.seamButtons = new Map();
    this.seamRow = el('div', 'h3cb-row');
    this.seamRow.append(el('span', 'h3ct-label', 'Seam cues'));
    const seamPills = el('div', 'h3cb-pills');
    for (const opt of SEAM_MODE_OPTIONS) {
      const pill = button(opt.label, opt.title, () => this.edit((bridge) => {
        bridge.seam_mode = opt.value;
      }), 'h3cb-pill-btn');
      pill.setAttribute('aria-pressed', 'false');
      this.seamButtons.set(opt.value, pill);
      seamPills.append(pill);
    }
    this.seamRow.append(seamPills);

    // Audio mode row (`edit` only)
    this.audioButtons = new Map();
    this.audioRow = el('div', 'h3cb-row');
    this.audioRow.append(el('span', 'h3ct-label', 'Audio'));
    const audioPills = el('div', 'h3cb-pills');
    for (const opt of AUDIO_MODE_OPTIONS) {
      const pill = button(opt.label, opt.title, () => this.edit((bridge) => {
        bridge.audio_mode = opt.value;
      }), 'h3cb-pill-btn');
      pill.setAttribute('aria-pressed', 'false');
      this.audioButtons.set(opt.value, pill);
      audioPills.append(pill);
    }
    this.audioRow.append(audioPills);

    // Legacy `replace` candidate review root (preserved for legacy timelines when backend allows it)
    this.allowedEl = el('div', 'h3ct-hint');
    this.regionEl = el('div', 'h3cb-state');
    this.protectedEl = el('ul', 'h3cb-list');
    this.protectedEl.setAttribute('aria-label', 'Footage kept around the cut');
    this.protectForm = this.buildProtectForm();
    this.previewButton = button('Play region in the full video', '', () => this.playRegion());
    this.confirmButton = button('Confirm region', '', () => this.edit((bridge) => {
      model.confirmRegion(bridge, this.item().region_key);
    }), 'h3ct-primary');
    this.useOriginalButton = button('Use original cut', 'Play the original footage at this cut; the candidates stay saved', () =>
      this.edit((bridge) => model.useOriginalCut(bridge)));
    const review = el('div', 'h3cb-row');
    review.append(this.previewButton, this.confirmButton, this.useOriginalButton);
    this.candidatesEl = el('ul', 'h3cb-list');
    this.candidatesEl.setAttribute('aria-label', 'Replacement candidates');
    this.noteEl = el('div', 'h3ct-hint h3cb-note', EXPERIMENTAL);
    this.replaceRoot = el('div', 'h3cb-prompt');
    this.replaceRoot.append(this.allowedEl, this.regionEl, this.protectedEl, this.protectForm, review, this.candidatesEl, this.noteEl);

    // Prompt + AI Draft Bridge
    this.promptEl = el('textarea', 'h3ct-text');
    this.promptEl.rows = 3;
    this.promptEl.setAttribute('aria-label', 'Bridge prompt');
    this.promptEl.placeholder = 'How the shot moves from the clip before into this one (optional if camera move or seam cue is picked)';
    this.promptEl.title = 'Compiled with any selected camera movement and seam cue; mentions are stripped';
    this.promptEl.addEventListener('input', () => {
      if (!this._guardTrackLock()) return;
      const bridge = model.bridgeOf(this.editor.state, this.editor.selected);
      if (!bridge) return;
      bridge.prompt = this.promptEl.value;
      this.editor.typed();
    });
    this.draftButton = button('AI Draft Bridge', 'Ask AI to draft a transition prompt from both clip edges (never auto-renders)',
      () => this.draftWithAI());
    this.draftNoteEl = el('div', 'h3ct-hint');
    this.draftNoteEl.setAttribute('role', 'status');
    this.draftNoteEl.hidden = true;
    const promptHead = el('div', 'h3cb-prompt-head');
    promptHead.append(el('span', 'h3ct-label', 'Bridge prompt'), this.draftButton);
    const prompt = el('div', 'h3cb-prompt');
    prompt.append(promptHead, this.promptEl, this.draftNoteEl);

    this.stateEl = el('div', 'h3cb-state');
    this.stateEl.setAttribute('role', 'status');
    this.panel = el('div', 'h3cb-root');
    this.panel.setAttribute('aria-label', 'Bridge');
    this.panel.append(
      head,
      this.migrationEl,
      this.badgesEl,
      row,
      this.cameraRow,
      this.seamRow,
      this.audioRow,
      this.replaceRoot,
      prompt,
      this.stateEl,
    );
    this.root = el('div', 'h3cb-wrap');
    if (typeof document.createTextNode === 'function' && !this.hint.firstChild) this.hint.append(document.createTextNode(''));
    this.root.append(this.hint, this.panel);
  }

  destroy() {
    this.cameraPicker?.destroy?.();
    this.cameraPicker = null;
    this.seamInspector?.destroy?.();
    this.seamInspector = null;
  }

  openSeamInspector({ index = this.editor.selected, overlap = null } = {}) {
    const target = this.editor?.clipActions?.isConnected ? this.editor.clipActions : (this.editor?.root ?? this.root);
    this.seamInspector ??= new SeamInspectorModal(this.editor, {eventTarget: target});
    this.seamInspector.eventTarget = target;
    return this.seamInspector.open({ index, overlap });
  }

  buildProtectForm() {
    const form = el('details', 'h3cb-prompt');
    form.append(el('summary', null, 'Protect footage'));
    this.protectBox = el('select', 'h3ct-select');
    this.protectBox.setAttribute('aria-label', 'Clip whose footage to protect');
    this.protectFrom = timeInput('Protect from (s of the clip)');
    this.protectTo = timeInput('Protect to (s of the clip)');
    this.protectLabel = el('input', 'h3ct-input');
    this.protectLabel.placeholder = 'What happens there';
    this.protectLabel.setAttribute('aria-label', 'Protected footage label');
    const add = button('Protect', 'Keep this footage out of any replacement region, on the take it plays now', () => this.protect());
    this.protectMessage = el('span', 'h3ct-hint problem');
    this.protectMessage.setAttribute('role', 'status');
    const row = el('div', 'h3cb-row');
    row.append(this.protectBox, field('From', this.protectFrom), field('To', this.protectTo), this.protectLabel, add,
      this.protectMessage);
    form.append(el('p', 'h3ct-hint', 'Mark a gesture, reaction or other moment the region must not take. Times are '
      + "seconds of the clip's own footage; the mark belongs to the take it plays now."), row);
    return form;
  }

  openCameraPicker() {
    if (this.editor.readOnly?.length) return;
    if (!this._guardTrackLock()) return;
    const bridge = model.bridgeOf(this.editor.state, this.editor.selected);
    if (!bridge || model.isReplacement(bridge)) return;
    this.cameraPicker ??= new CameraPickerModal({
      modes: ['movement'],
      showRigPosition: false,
      allowCombine: true,
      title: 'Pick bridge camera movement',
      subtitle: 'Choose up to 2 orthogonal camera moves to carry the shot across the cut',
      applyLabel: 'Apply movement',
      quickMovementIds: BRIDGE_QUICK_MOVEMENT_IDS,
      onApply: (patch, selection) => {
        if (!this._guardTrackLock()) {
          return {ok: false, error: tracks.trackLockedMessage(this.editor.state, this.editor.box?.()?.track)};
        }
        const live = model.bridgeOf(this.editor.state, this.editor.selected);
        if (!live) return {ok: false, error: 'Bridge no longer exists.'};
        const movement = String(patch.camera_movement || selection?.variant?.cues?.camera_movement || selection?.movement?.label || '').trim();
        if (!movement) return {ok: false, error: 'Select a camera movement first.'};
        const secondaryMovement = String(patch.camera_secondary_movement || selection?.secondaryVariant?.cues?.camera_movement || selection?.secondaryMovement?.label || '').trim();
        const secondaryDirection = String(patch.camera_secondary_direction ?? selection?.secondaryVariant?.cues?.camera_direction ?? '').trim();
        const cam = {
          ...(selection?.movementId ? {movement_id: selection.movementId} : {}),
          ...(selection?.variantId ? {variant_id: selection.variantId} : {}),
          movement,
          ...(patch.camera_direction ? {direction: String(patch.camera_direction).trim()} : {}),
          ...(selection?.cameraSpeed ? {speed: selection.cameraSpeed.toLowerCase()} : {}),
          ...(selection?.cameraAmplitude ? {amplitude: selection.cameraAmplitude.toLowerCase()} : {}),
          ...(secondaryMovement ? {
            ...(selection?.secondaryMovementId ? {secondary_movement_id: selection.secondaryMovementId} : {}),
            ...(selection?.secondaryVariantId ? {secondary_variant_id: selection.secondaryVariantId} : {}),
            secondary_movement: secondaryMovement,
            ...(secondaryDirection ? {secondary_direction: secondaryDirection} : {}),
          } : {}),
        };
        this.editor.host?.undoStep?.();
        live.camera = cam;
        this.editor.commit();
        this.editor.host?.undoStep?.();
        return {ok: true};
      },
      onClear: () => {
        if (!this._guardTrackLock()) {
          return {ok: false, error: tracks.trackLockedMessage(this.editor.state, this.editor.box?.()?.track)};
        }
        const live = model.bridgeOf(this.editor.state, this.editor.selected);
        if (!live) return {ok: true};
        this.editor.host?.undoStep?.();
        delete live.camera;
        this.editor.commit();
        this.editor.host?.undoStep?.();
        return {ok: true};
      },
    });
    const cam = bridge.camera ?? null;
    const initialSelection = cam ? {
      movementId: cam.movement_id ?? null,
      variantId: cam.variant_id ?? null,
      movement: cam.movement ?? '',
      direction: cam.direction ?? '',
      secondaryMovementId: cam.secondary_movement_id ?? null,
      secondaryVariantId: cam.secondary_variant_id ?? null,
      secondaryMovement: cam.secondary_movement ?? '',
      secondaryDirection: cam.secondary_direction ?? '',
      cameraSpeed: cam.speed ?? null,
      cameraAmplitude: cam.amplitude ?? null,
    } : null;
    const currentCues = cam ? {
      camera_movement: cam.movement ?? '',
      camera_direction: cam.direction ?? '',
      camera_secondary_movement: cam.secondary_movement ?? '',
      camera_secondary_direction: cam.secondary_direction ?? '',
      camera_speed: cam.speed ?? '',
      camera_amplitude: cam.amplitude ?? '',
    } : {};
    this.cameraPicker.open({
      initialMode: 'movement',
      currentCues,
      initialSelection,
      readOnly: Boolean(this.editor.readOnly?.length),
    });
  }

  item() {
    return this.editor.stale ? undefined : this.editor.bridgeStatusOf(this.editor.box()?.id);
  }

  _guardTrackLock(box = this.editor.box?.()) {
    if (typeof this.editor.guardTrackLock === 'function') {
      return this.editor.guardTrackLock(box) !== false;
    }
    if (box && tracks.isBoxOnLockedTrack(this.editor.state, box)) {
      const msg = tracks.trackLockedMessage(this.editor.state, box.track);
      if (typeof this.editor.notifyTrackLocked === 'function') this.editor.notifyTrackLocked(msg);
      else this.editor.host?.showStatusToast?.(msg, {error: true});
      return false;
    }
    return true;
  }

  add(mode) {
    if (!this._guardTrackLock()) return;
    model.insertBridge(this.editor.state, this.editor.selected, mode);
    this.editor.commit();
  }

  edit(change, renderPanel = true) {
    if (!this._guardTrackLock()) return;
    const bridge = model.bridgeOf(this.editor.state, this.editor.selected);
    if (!bridge) return;
    change(bridge);
    this.editor.commit(renderPanel);
  }

  protect() {
    if (!this._guardTrackLock()) return;
    const editor = this.editor, item = this.item();
    const index = editor.state.boxes.findIndex((box) => box.id === this.protectBox.value);
    const take = item?.takes?.[this.protectBox.value];
    if (index < 0 || !take) { this.protectMessage.textContent = 'Render this clip first.'; return; }
    const start = Math.floor(Number(this.protectFrom.value) * model.FPS + 1e-6);
    const end = Math.ceil(Number(this.protectTo.value) * model.FPS - 1e-6);
    const frames = editor.state.boxes[index].frames;
    if (this.protectFrom.value === '' || this.protectTo.value === '' || !Number.isFinite(start) || !Number.isFinite(end)
      || start < 0 || end <= start || end > frames) {
      this.protectMessage.textContent = `Choose a range inside clip ${index + 1}'s ${clock(frames)} s.`;
      return;
    }
    this.protectMessage.textContent = '';
    const value = editor.state.dialogue ??= {version: 1, cues: []};
    const used = new Set((value.observed ?? []).map((mark) => mark.id));
    let n = 1;
    while (used.has(`o${n}`)) n += 1;
    value.observed = [...value.observed ?? [], {id: `o${n}`, box: this.protectBox.value, take, start, end,
      label: this.protectLabel.value.trim()}];
    this.protectLabel.value = '';
    editor.commit();
  }

  unprotect(id) {
    if (!this._guardTrackLock()) return;
    const value = this.editor.state.dialogue;
    if (!value?.observed) return;
    value.observed = value.observed.filter((mark) => mark.id !== id);
    this.editor.commit();
  }

  // The region with a second either side, on the full video's clock, which rendered inserting bridges lengthen.
  playRegion() {
    const editor = this.editor, region = this.item()?.region;
    if (!region) return;
    const index = editor.selected;
    const inserted = model.keptBridges(editor.state).filter((bridge) => !model.isZeroTimeBridge(bridge) && bridge.bypass !== true
      && editor.state.boxes.findIndex((box) => box.id === bridge.before) <= index
      && editor.bridgeStatusOf(bridge.before)?.status === 'done').reduce((sum, bridge) => sum + bridge.frames, 0);
    this.root.dispatchEvent(new CustomEvent('h3c-play-region', {bubbles: true, detail: {
      start: Math.max(0, region.start + inserted - model.FPS) / model.FPS, end: (region.end + inserted + model.FPS) / model.FPS}}));
  }

  playCandidate(file, label) {
    this.root.dispatchEvent(new CustomEvent('h3c-play-candidate', {bubbles: true,
      detail: {box: this.editor.box().id, file, label}}));
  }

  // Why the server renders no legacy replacement bridges, or ''.
  unavailable() {
    return this.editor.status?.replacement_unavailable ?? '';
  }

  // Why a Bridge creation mode button is disabled, or '' when enabled.
  blocked(mode) {
    const editor = this.editor;
    if (editor.stale) return WAIT;
    if (!editor.status?.ok) return editor.status?.error || WAIT;
    if (editor.status.unavailable) return editor.status.unavailable;
    const box = editor.box?.();
    if (box && tracks.isBoxOnLockedTrack(editor.state, box)) {
      return tracks.trackLockedMessage(editor.state, box.track);
    }
    const index = editor.selected;
    if (mode === 'replace') return this.unavailable() && sentence(this.unavailable());
    if ((mode === 'insert' || mode === 'flf2va') && model.lockedClips(editor.state).length) return LOCKED;
    const problem = model.bridgeProblem(editor.state, index, mode);
    if (problem) return problem;
    const beforeIdx = tracks.enabled(editor.state) ? tracks.previousIndex(editor.state, index) : index > 0 ? index - 1 : null;
    const pair = beforeIdx !== null ? [beforeIdx, index] : [index];
    const waiting = pair
      .filter((idx) => !['done', 'outdated'].includes(editor.statusOf(editor.state.boxes[idx])?.status))
      .map((idx) => idx + 1);
    return waiting.length ? `Render ${waiting.map((n) => `clip ${n}`).join(' and ')} first.` : '';
  }

  async draftWithAI() {
    const editor = this.editor;
    const index = editor.selected;
    const box = editor.box();
    if (!this._guardTrackLock(box)) return null;
    const bridge = box ? model.bridgeOf(editor.state, index) : undefined;
    if (!bridge || model.isReplacement(bridge) || this.drafting) return null;
    const beforeIdx = tracks.enabled(editor.state) ? tracks.previousIndex(editor.state, index) : index > 0 ? index - 1 : null;
    if (beforeIdx === null) return null;
    const beforeBox = editor.state.boxes[beforeIdx];
    const targetBoxId = box.id;
    const mode = model.bridgeMode(bridge);
    const isEdit = mode === 'edit';
    const isFlf = mode === 'flf2va';
    this.drafting = true;
    this.draftNoteBoxId = targetBoxId;
    this.draftNoteEl.textContent = 'Drafting bridge prompt…';
    this.draftNoteEl.classList.remove('problem');
    this.draftNoteEl.hidden = false;
    this.render();
    try {
      let result;
      if (typeof editor.host?.draftBridge === 'function') {
        result = await editor.host.draftBridge({
          beforeBoxId: beforeBox.id,
          afterBoxId: box.id,
          bridgeMode: mode,
          ...(isEdit ? { leftFrames: bridge.left, rightFrames: bridge.right, audioMode: bridge.audio_mode ?? 'keep_original' }
            : { bridgeFrames: bridge.frames }),
          ...(bridge.camera ? { camera: structuredClone(bridge.camera) } : {}),
          ...(isEdit || isFlf ? { seamMode: bridge.seam_mode ?? 'auto' } : {}),
        });
      } else if (typeof editor.host?.storyClient?.draftBridge === 'function') {
        result = await editor.host.storyClient.draftBridge({
          timeline: JSON.parse(model.serialize(editor.state)),
          before_box_id: beforeBox.id,
          after_box_id: box.id,
          bridge_mode: mode,
          ...(isEdit ? { left_frames: bridge.left, right_frames: bridge.right, audio_mode: bridge.audio_mode ?? 'keep_original' }
            : { bridge_frames: bridge.frames }),
          ...(bridge.camera ? { camera: structuredClone(bridge.camera) } : {}),
          ...(isEdit || isFlf ? { seam_mode: bridge.seam_mode ?? 'auto' } : {}),
        });
      } else {
        throw new Error('AI Draft Bridge is unavailable on this host.');
      }
      const liveBox = this.editor.box?.();
      if (liveBox?.id !== targetBoxId) return result;
      if (!this._guardTrackLock(liveBox)) return result;
      const liveBridge = model.bridgeOf(this.editor.state, this.editor.selected);
      if (!liveBridge) return result;
      const drafted = String(result?.prompt ?? '').trim();
      if (!drafted) throw new Error(result?.error || 'AI returned an empty bridge prompt.');
      this.editor.host?.undoStep?.();
      liveBridge.prompt = drafted;
      this.promptEl.value = drafted;
      this.editor.commit();
      this.editor.host?.undoStep?.();
      this.draftNoteBoxId = targetBoxId;
      this.draftNoteEl.textContent = result?.note || 'Drafted bridge prompt. Review it, then press Render bridge.';
      this.draftNoteEl.classList.remove('problem');
      this.draftNoteEl.hidden = false;
      return result;
    } catch (error) {
      if (this.editor.box()?.id === targetBoxId) {
        this.draftNoteBoxId = targetBoxId;
        this.draftNoteEl.textContent = error?.message ?? String(error);
        this.draftNoteEl.classList.add('problem');
        this.draftNoteEl.hidden = false;
      }
      return null;
    } finally {
      this.drafting = false;
      this.render();
    }
  }

  _syncLengthOptions(mode, currentFrames) {
    const presets = mode === 'edit' ? model.EDIT_BRIDGE_PRESETS
      : mode === 'flf2va' ? model.FLF2VA_BRIDGE_PRESETS
      : model.BRIDGE_FRAMES;
    const allowCustom = mode === 'edit' || mode === 'flf2va';
    if (this._lengthMode !== mode) {
      this._lengthMode = mode;
      const opts = presets.map((frames) => {
        const opt = el('option', null, `${frames}f · ${clock(frames)} s`);
        opt.value = String(frames);
        return opt;
      });
      if (allowCustom) {
        const customOpt = el('option', null, `Custom (${model.BRIDGE_MIN_FRAMES}–${model.BRIDGE_MAX_FRAMES}f)`);
        customOpt.value = 'custom';
        opts.push(customOpt);
      }
      this.lengthSelect.replaceChildren(...opts);
    }
    const isPreset = presets.includes(currentFrames);
    const showCustom = allowCustom && (this._customLengthOpen || !isPreset);
    this.lengthSelect.value = showCustom ? 'custom' : String(isPreset ? currentFrames : presets[0]);
    this.customLengthInput.hidden = !showCustom;
    if (showCustom && document.activeElement !== this.customLengthInput) {
      this.customLengthInput.value = String(currentFrames);
    }
  }

  renderField(index) {
    const editBlocked = this.blocked('edit');
    const flfBlocked = this.blocked('flf2va');
    const insertBlocked = this.blocked('insert');
    const replaceBlocked = this.blocked('replace');
    const locked = model.lockedClips(this.editor.state).length > 0;

    this.editButton.disabled = !!editBlocked;
    this.editButton.title = editBlocked || `Replace the tail of clip ${index} and head of clip ${index + 1} in place with zero duration change; keeps locked audio in sync`;
    this.flf2vaButton.disabled = !!flfBlocked;
    this.flf2vaButton.title = flfBlocked || `Insert unique transition frames between clip ${index}'s last frame and clip ${index + 1}'s first frame`;
    this.insertButton.disabled = !!insertBlocked;
    this.insertButton.title = insertBlocked || `Add new continuation frames moving from clip ${index}'s end into clip ${index + 1}'s start`;
    this.replaceButton.hidden = !!this.unavailable();
    this.replaceButton.disabled = !!replaceBlocked;
    this.replaceButton.title = replaceBlocked || `Regenerate a reviewed region around this cut with exactly as many frames. Experimental`;
    const seamCheck = canInspectSeam(this.editor, index);
    this.fieldInspectSeamButton.disabled = !seamCheck.ok;
    this.fieldInspectSeamButton.title = seamCheck.ok
      ? BRIDGE_COPY.inspectSeamTooltip
      : seamCheck.reason;

    let hint = '';
    if (editBlocked && flfBlocked && insertBlocked) {
      hint = editBlocked === WAIT ? WAIT : editBlocked;
    } else if (locked && !editBlocked) {
      hint = 'Locked recording active: use In-Place Replace (0s) to keep audio in sync.';
    } else if (insertBlocked && insertBlocked !== LOCKED && insertBlocked !== WAIT && editBlocked) {
      hint = `Insert bridge: ${insertBlocked}`;
    }
    setText(this.hint, hint);
    this.hint.hidden = !hint;
  }

  renderReplacement(bridge, item, index, problem) {
    const editor = this.editor;
    const frames = bridge.left + bridge.right;
    this.leftInput.min = '0';
    this.leftInput.max = String(frames);
    if (document.activeElement !== this.leftInput) this.leftInput.value = String(bridge.left);
    this.rightEl.textContent = `· after: ${bridge.right}`;
    const proposal = item?.proposal;
    const proposed = proposal && (proposal[0] !== frames || proposal[1] !== bridge.left);
    this.suggestButton.hidden = !proposed;
    this.suggestButton.title = proposed ? `Replace ${proposal[0]} frames, ${proposal[1]} before the cut: the most even split `
      + 'that keeps protected footage' : '';
    const allowed = allowedRanges(item?.options, frames);
    this.allowedEl.textContent = !item ? '' : allowed ? `Allowed before the cut for ${frames} frames: ${allowed}.`
      : `No split of ${frames} frames fits here.${item.proposal ? '' : ' Keep the cut, or shorten or move what protects the footage.'}`;
    this.regionEl.textContent = item?.region ? regionText(item.region, index) : '';
    const number = (id) => editor.state.boxes.findIndex((box) => box.id === id) + 1;
    this.protectedEl.replaceChildren(...(item?.protected ?? []).map((mark) => {
      const line = el('li', mark.kind === 'voiceover' ? '' : 'problem');
      line.append(el('span', null, protectionLine(mark, number(mark.box))));
      if (mark.kind === 'observed') line.append(button('Remove', 'Stop protecting this footage', () => this.unprotect(mark.id)));
      return line;
    }));
    this.protectedEl.hidden = !item?.protected?.length;
    const ends = [editor.state.boxes[index - 1], editor.state.boxes[index]];
    const chosen = this.protectBox.value;
    this.protectBox.replaceChildren(...ends.map((box, n) => {
      const option = el('option', null, `Clip ${index + n}`); option.value = box.id; return option;
    }));
    if (ends.some((box) => box.id === chosen)) this.protectBox.value = chosen;
    this.protectForm.hidden = !item?.takes;
    const fullReady = !!editor.status?.full_video;
    const fullBuildable = fullReady || (editor.status?.video_export?.mode === 'full' && editor.status?.video_export?.can_build);
    this.previewButton.disabled = !item?.region || !fullBuildable;
    this.previewButton.title = !fullBuildable ? 'Render every clip first; the region plays in the full video'
      : fullReady ? 'Play the region, with a second either side, in the full video with its recordings'
      : 'Build a fast preview and play the region, with a second either side, in the full video';
    const confirmable = item?.status === 'review' && !!item.region_key && !problem;
    this.confirmButton.disabled = !confirmable;
    this.confirmButton.textContent = item?.reviewed ? 'Region confirmed ✓' : 'Confirm region';
    this.confirmButton.title = item?.reviewed ? 'You confirmed this exact region; changing it asks again'
      : confirmable ? 'Confirm these exact frames for replacement, after watching them with the recording'
        : item ? replacementLine(item, problem).text
          : ((!editor.stale && (editor.status?.unavailable || (!editor.status?.ok && editor.status?.error))) || WAIT);
    this.useOriginalButton.hidden = !bridge.selected;
    this.candidatesEl.replaceChildren(...(item?.candidates ?? []).map((candidate, n) => {
      const selected = bridge.selected === candidate.candidate;
      const line = el('li', candidate.state === 'current' ? '' : 'problem');
      line.append(el('span', null, candidateLine(candidate, n + 1, selected)));
      const label = `Candidate ${n + 1} before clip ${index + 1}`;
      if (candidate.preview) {
        line.append(button('In context', 'Play the candidate between the surviving footage, with the recording',
          () => this.playCandidate(candidate.preview.file, `${label} · in context`)),
        button('Original', 'Play the original footage of the same moment, with the same recording',
          () => this.playCandidate(candidate.preview.original, `${label} · original cut`)));
      }
      if (candidate.video) {
        line.append(button('Candidate', 'Play only the replaced frames', () => this.playCandidate(candidate.video, label)));
      }
      const select = button(selected ? 'Selected' : 'Select', selected ? 'This candidate plays in the full video while it stays current'
        : 'Play this candidate in the full video in place of the original footage', () => this.edit((record) => {
        model.selectCandidate(record, candidate.candidate);
      }));
      select.disabled = selected || candidate.state !== 'current' || !item.reviewed;
      line.append(select);
      return line;
    }));
    this.candidatesEl.hidden = !item?.candidates?.length;
  }

  clearDraftNote() {
    this.draftNoteBoxId = null;
    this.draftNoteEl.textContent = '';
    this.draftNoteEl.classList.remove('problem');
    this.draftNoteEl.hidden = true;
  }

  render() {
    const editor = this.editor;
    const index = editor.selected;
    const box = editor.box();
    const fresh = index > 0 && !!box?.cut;
    const bridge = fresh ? model.bridgeOf(editor.state, index) : undefined;
    this.field.hidden = !fresh || !!bridge;
    this.panel.hidden = !bridge;
    if (fresh && !bridge) this.renderField(index);
    else this.hint.hidden = true;
    if (!bridge) {
      this.clearDraftNote();
      return;
    }

    const mode = model.bridgeMode(bridge);
    const replacing = mode === 'replace';
    const isEdit = mode === 'edit';
    const isFlf = mode === 'flf2va';
    const trackLocked = tracks.isBoxOnLockedTrack(editor.state, box);
    const readOnly = (editor.readOnly?.length ?? 0) > 0 || trackLocked;

    if (replacing || this.draftNoteBoxId !== box.id) this.clearDraftNote();

    const item = editor.stale ? undefined : editor.bridgeStatusOf(box.id);
    const problem = model.bridgeProblem(editor.state, index);
    const line = replacing ? replacementLine(item, problem) : bridgeLine(item, problem, bridge);

    this.titleEl.textContent = `${replacing ? 'Replacement' : 'Bridge'} before clip ${index + 1}`;
    this.modeSelect.value = mode;
    this.modeSelect.disabled = readOnly;
    const locked = model.lockedClips(editor.state).length > 0;
    for (const opt of this.modeSelect.options) {
      if (opt.value === 'replace') {
        opt.hidden = !replacing;
        opt.disabled = !!this.unavailable();
      } else if (opt.value === 'insert' || opt.value === 'flf2va') {
        opt.disabled = locked && mode !== opt.value;
      } else {
        opt.disabled = false;
      }
    }
    this.modeSelect.title = locked ? LOCKED : BRIDGE_COPY.modeSelectTooltip;

    // Migration banner for disabled legacy `replace`
    this.migrationEl.hidden = !(replacing && !!this.unavailable());

    // Bypass toggle (all 3 Join Bridge modes)
    this.bypassButton.hidden = replacing;
    this.bypassButton.disabled = readOnly;
    this.bypassButton.setAttribute('aria-pressed', String(bridge.bypass === true));
    this.bypassButton.textContent = bridge.bypass === true ? 'Bypassed' : 'Bypass';
    this.removeButton.disabled = readOnly;
    if (this.migrateButton) this.migrateButton.disabled = readOnly;
    if (this.rollButton) this.rollButton.disabled = readOnly;
    this.suggestButton.disabled = readOnly;

    // Length & split controls
    const totalFrames = model.isZeroTimeBridge(bridge) ? ((Number(bridge.left) || 0) + (Number(bridge.right) || 0)) : (Number(bridge.frames) || 29);
    this._syncLengthOptions(mode, totalFrames);
    this.lengthSelect.disabled = readOnly;
    this.customLengthInput.disabled = readOnly;

    this.splitWrap.hidden = !(isEdit || replacing);
    this.leftField.hidden = !(isEdit || replacing);
    this.splitSlider.hidden = !isEdit;
    this.suggestButton.hidden = !replacing;
    if (isEdit) {
      this.leftInput.min = '1';
      this.leftInput.max = String(Math.max(1, totalFrames - 1));
      this.leftInput.disabled = readOnly;
      if (document.activeElement !== this.leftInput) this.leftInput.value = String(bridge.left);
      this.rightEl.textContent = `· After cut: ${bridge.right}`;
      this.splitSlider.min = '1';
      this.splitSlider.max = String(Math.max(1, totalFrames - 1));
      this.splitSlider.disabled = readOnly;
      this.splitSlider.value = String(bridge.left);
    }

    // Camera move bar (`insert`, `flf2va`, `edit`)
    this.cameraRow.hidden = replacing;
    const camLabel = formatBridgeCamera(bridge.camera);
    this.cameraSummaryEl.textContent = camLabel || 'None (optional)';
    this.cameraSummaryEl.classList.toggle('muted', !camLabel);
    this.cameraPickButton.disabled = readOnly;
    this.cameraClearButton.hidden = !bridge.camera;
    this.cameraClearButton.disabled = readOnly;

    // Seam cues (`flf2va`, `edit`)
    this.seamRow.hidden = !(isEdit || isFlf);
    const activeSeam = bridge.seam_mode ?? 'auto';
    for (const [val, btn] of this.seamButtons) {
      btn.setAttribute('aria-pressed', String(activeSeam === val));
      btn.disabled = readOnly;
    }

    // Audio mode (`edit` only)
    this.audioRow.hidden = !isEdit;
    const activeAudio = bridge.audio_mode ?? 'keep_original';
    for (const [val, btn] of this.audioButtons) {
      btn.setAttribute('aria-pressed', String(activeAudio === val));
      btn.disabled = readOnly;
    }

    // Legacy replace controls
    this.replaceRoot.hidden = !replacing || item?.status === 'unavailable' || !!this.unavailable();
    this.seedInput.value = bridge.seed ?? '';
    this.seedInput.disabled = readOnly;
    if (this.promptEl.value !== (bridge.prompt ?? '')) this.promptEl.value = bridge.prompt ?? '';
    this.promptEl.disabled = readOnly;

    this.stateEl.textContent = line.text;
    this.stateEl.classList.toggle('problem', line.problem);
    this.panel.classList.toggle('problem', line.problem);

    const badges = replacing ? [] : bridgeBadges(editor.state, index, item, bridge);
    this.badgesEl.hidden = !badges.length;
    this.badgesEl.replaceChildren(...badges.map((badge) => {
      const cls = badge.kind === 'stale' ? 'stale' : badge.kind === 'bypassed' ? 'muted' : 'warn';
      const chip = el('span', `h3cb-badge ${cls}`, badge.text);
      chip.title = badge.title;
      return chip;
    }));

    const canDraft = typeof editor.host?.draftBridge === 'function' || typeof editor.host?.storyClient?.draftBridge === 'function';
    this.draftButton.hidden = replacing;
    this.draftButton.textContent = this.drafting ? 'Drafting…' : 'AI Draft Bridge';
    this.draftButton.disabled = replacing || this.drafting || !canDraft || readOnly;
    this.draftButton.title = canDraft
      ? 'Ask AI to draft a transition prompt from both clip edges (never auto-renders)'
      : 'Connect Generate Text or configure an AI story provider to draft a bridge prompt';

    if (replacing && !this.unavailable()) this.renderReplacement(bridge, item, index, problem);

    this.renderButton.textContent = replacing ? 'Render candidate' : 'Render bridge';
    let why;
    if (editor.queuing) why = 'Wait until the run is queued.';
    else if (editor.host?.batchActive?.()) why = 'A server batch is running. Pause it first to render this bridge.';
    else if (problem) why = problem;
    else if (!item) why = (!editor.stale && (editor.status?.unavailable || (!editor.status?.ok && editor.status?.error))) || WAIT;
    else if (replacing) {
      why = editor.host.projectAttached === true ? 'Replacement candidates render from the graph; this project renders '
        + 'through the API, which leaves replacements to the Studio.'
        : ['unavailable', 'problem', 'waiting', 'review'].includes(item.status) ? line.text : '';
    } else why = item.status === 'problem' || item.status === 'waiting' ? line.text : '';
    this.renderButton.disabled = readOnly || !!why;
    this.renderButton.title = why || (replacing ? CANDIDATE : RENDER);

    const take = replacing ? null : editor.bridgeStatusOf(box.id)?.video;
    this.playButton.hidden = replacing;
    this.playButton.disabled = !take;
    this.playButton.title = take ? 'Play the bridge’s take in the player' : 'The bridge has no take yet';

    const joinRegion = !replacing && typeof editor.joinPreviewRegion === 'function' ? editor.joinPreviewRegion() : null;
    this.playJoinButton.hidden = replacing || !joinRegion;
    this.playJoinButton.disabled = !joinRegion;

    const seamCheck = canInspectSeam(editor, index);
    this.inspectSeamButton.hidden = replacing;
    this.inspectSeamButton.disabled = !seamCheck.ok;
    this.inspectSeamButton.title = seamCheck.ok
      ? BRIDGE_COPY.inspectSeamTooltip
      : seamCheck.reason;
  }
}

export const CUT_TRANSITION_TYPE_OPTIONS = [
  { value: 'none', label: 'None (Hard cut)' },
  { value: 'cross_dissolve', label: 'Cross dissolve' },
  { value: 'dip_to_black', label: 'Dip to black' },
  { value: 'dip_to_white', label: 'Dip to white' },
  { value: 'wipe', label: 'Wipe' },
];

export const WIPE_DIRECTION_OPTIONS = [
  { value: 'left', label: 'Left' },
  { value: 'right', label: 'Right' },
  { value: 'up', label: 'Up' },
  { value: 'down', label: 'Down' },
];

export const CUT_TRANSITION_FRAME_PRESETS = [6, 12, 24, 36];

export class CutTransitionPanel {
  // editor: the Timeline editor; manages deterministic CPU cut transitions and J/L audio split edits.
  constructor(editor) {
    injectStyle();
    this.editor = editor;

    this.root = el('div', 'h3cb-wrap');
    this.panel = el('div', 'h3cb-root');
    this.root.append(this.panel);

    // Header
    this.titleEl = el('span', 'h3cb-title', 'Cut transition (CPU, 0s)');
    this.badgeEl = el('span', 'h3cb-badge');
    this.badgeEl.hidden = true;
    this.bypassButton = button('Bypass', 'Toggle transition bypass without losing settings', () => {
      if (!this._guardTrackLock()) return;
      const existing = model.cutTransitionOf(editor.state, editor.selected);
      if (!existing) return;
      model.setCutTransition(editor.state, editor.selected, { bypass: existing.bypass !== true });
      editor.commit();
    }, 'h3cb-bypass');
    this.bypassButton.setAttribute('aria-pressed', 'false');
    this.removeButton = button('Clear', 'Remove cut transition and J/L split settings', () => {
      if (!this._guardTrackLock()) return;
      model.removeCutTransition(editor.state, editor.selected);
      editor.commit();
    });
    const head = el('div', 'h3cb-head');
    head.append(this.titleEl, this.badgeEl, this.bypassButton, this.removeButton);

    // Visual transition row
    this.typeSelect = el('select', 'h3ct-select');
    this.typeSelect.setAttribute('aria-label', 'Transition type');
    for (const opt of CUT_TRANSITION_TYPE_OPTIONS) {
      const o = el('option', null, opt.label);
      o.value = opt.value;
      this.typeSelect.append(o);
    }
    this.typeSelect.addEventListener('change', () => {
      if (!this._guardTrackLock()) return;
      const nextType = this.typeSelect.value;
      const existing = model.cutTransitionOf(editor.state, editor.selected);
      const nextFrames = nextType === 'none' ? 0 : (existing?.frames > 0 ? existing.frames : 12);
      model.setCutTransition(editor.state, editor.selected, { type: nextType, frames: nextFrames });
      editor.commit();
    });

    this.framesInput = el('input', 'h3ct-number');
    this.framesInput.type = 'number';
    this.framesInput.min = '0';
    this.framesInput.max = String(model.CUT_TRANSITION_MAX_FRAMES);
    this.framesInput.step = '1';
    this.framesInput.setAttribute('aria-label', 'Transition frames');
    markCommittedNumberInput(this.framesInput);
    this.framesInput.addEventListener('change', () => {
      if (!this._guardTrackLock()) return;
      const val = Math.max(0, Math.min(model.CUT_TRANSITION_MAX_FRAMES, Math.round(Number(this.framesInput.value) || 0)));
      model.setCutTransition(editor.state, editor.selected, { frames: val });
      editor.commit();
      this.framesInput.value = String(val);
      markCommittedNumberInput(this.framesInput, String(val));
    });

    this.presetButtons = new Map();
    this.presetsRow = el('div', 'h3cb-pills');
    for (const n of CUT_TRANSITION_FRAME_PRESETS) {
      const btn = el('button', 'h3cb-pill-btn', `${n}f`);
      btn.type = 'button';
      btn.title = `${n} frames (${(n / model.FPS).toFixed(2)} s at 24 fps)`;
      btn.setAttribute('aria-pressed', 'false');
      btn.addEventListener('click', (e) => {
        e.preventDefault();
        if (!this._guardTrackLock()) return;
        const existing = model.cutTransitionOf(editor.state, editor.selected);
        const trType = existing?.type && existing.type !== 'none' ? existing.type : 'cross_dissolve';
        model.setCutTransition(editor.state, editor.selected, { type: trType, frames: n });
        editor.commit();
      });
      this.presetButtons.set(n, btn);
      this.presetsRow.append(btn);
    }

    this.directionSelect = el('select', 'h3ct-select');
    this.directionSelect.setAttribute('aria-label', 'Wipe direction');
    for (const opt of WIPE_DIRECTION_OPTIONS) {
      const o = el('option', null, opt.label);
      o.value = opt.value;
      this.directionSelect.append(o);
    }
    this.directionSelect.addEventListener('change', () => {
      if (!this._guardTrackLock()) return;
      model.setCutTransition(editor.state, editor.selected, { direction: this.directionSelect.value });
      editor.commit();
    });
    this.directionField = field('Direction', this.directionSelect);

    this.framesField = field('Frames', this.framesInput);
    const visualRow = el('div', 'h3cb-row');
    visualRow.append(field('Visual', this.typeSelect), this.framesField, this.presetsRow, this.directionField);

    // Audio J/L split-edit row
    this.audioOffsetInput = el('input', 'h3ct-number');
    this.audioOffsetInput.type = 'number';
    this.audioOffsetInput.min = String(-model.CUT_TRANSITION_MAX_FRAMES);
    this.audioOffsetInput.max = String(model.CUT_TRANSITION_MAX_FRAMES);
    this.audioOffsetInput.step = '1';
    this.audioOffsetInput.setAttribute('aria-label', 'Audio offset frames');
    this.audioOffsetInput.title = 'Negative = J-cut (incoming audio starts early), Positive = L-cut (outgoing audio trails past cut)';
    markCommittedNumberInput(this.audioOffsetInput);
    this.audioOffsetInput.addEventListener('change', () => {
      if (!this._guardTrackLock()) return;
      const val = Math.max(-model.CUT_TRANSITION_MAX_FRAMES, Math.min(model.CUT_TRANSITION_MAX_FRAMES, Math.round(Number(this.audioOffsetInput.value) || 0)));
      model.setCutTransition(editor.state, editor.selected, { audio_offset: val });
      editor.commit();
      this.audioOffsetInput.value = String(val);
      markCommittedNumberInput(this.audioOffsetInput, String(val));
    });

    this.audioCrossfadeInput = el('input', 'h3ct-number');
    this.audioCrossfadeInput.type = 'number';
    this.audioCrossfadeInput.min = '0';
    this.audioCrossfadeInput.max = String(model.CUT_TRANSITION_MAX_FRAMES);
    this.audioCrossfadeInput.step = '1';
    this.audioCrossfadeInput.setAttribute('aria-label', 'Audio crossfade frames');
    this.audioCrossfadeInput.title = 'Raised-cosine audio crossfade duration across the audio cut (0 = 3 ms de-click)';
    markCommittedNumberInput(this.audioCrossfadeInput);
    this.audioCrossfadeInput.addEventListener('change', () => {
      if (!this._guardTrackLock()) return;
      const val = Math.max(0, Math.min(model.CUT_TRANSITION_MAX_FRAMES, Math.round(Number(this.audioCrossfadeInput.value) || 0)));
      model.setCutTransition(editor.state, editor.selected, { audio_crossfade: val });
      editor.commit();
      this.audioCrossfadeInput.value = String(val);
      markCommittedNumberInput(this.audioCrossfadeInput, String(val));
    });

    this.splitTag = el('span', 'h3cb-badge muted');
    this.splitTag.hidden = true;
    const audioRow = el('div', 'h3cb-row');
    audioRow.append(
      field('Audio J/L (f)', this.audioOffsetInput),
      field('Audio fade (f)', this.audioCrossfadeInput),
      this.splitTag,
    );

    // Conflict / status line
    this.stateEl = el('div', 'h3cb-state');
    this.bypassBridgeBtn = button('Bypass AI bridge', 'Bypass the active AI bridge on this cut so the deterministic transition can run', () => {
      if (!this._guardTrackLock()) return;
      const br = model.bridgeOf(editor.state, editor.selected);
      if (br) {
        br.bypass = true;
        editor.commit();
      }
    });
    this.bypassBridgeBtn.hidden = true;
    const footRow = el('div', 'h3cb-row');
    footRow.append(this.stateEl, this.bypassBridgeBtn);

    this.panel.append(head, visualRow, audioRow, footRow);
  }

  _guardTrackLock(box = this.editor.box?.()) {
    if (typeof this.editor.guardTrackLock === 'function') {
      return this.editor.guardTrackLock(box) !== false;
    }
    if (box && tracks.isBoxOnLockedTrack(this.editor.state, box)) {
      const msg = tracks.trackLockedMessage(this.editor.state, box.track);
      if (typeof this.editor.notifyTrackLocked === 'function') this.editor.notifyTrackLocked(msg);
      else this.editor.host?.showStatusToast?.(msg, {error: true});
      return false;
    }
    return true;
  }

  render() {
    const editor = this.editor;
    const index = editor.selected;
    const box = editor.box?.();
    const fresh = index > 0 && Boolean(box?.cut);
    this.root.hidden = !fresh;
    if (!fresh) return;

    const trackLocked = tracks.isBoxOnLockedTrack(editor.state, box);
    const readOnly = (editor.readOnly?.length ?? 0) > 0 || trackLocked;
    const tr = model.cutTransitionOf(editor.state, index);
    const problem = model.cutTransitionProblem(editor.state, index);
    const br = model.bridgeOf(editor.state, index);
    const hasConflict = Boolean(tr && model.isCutTransitionVisualActive(tr) && br && br.bypass !== true);

    const trType = tr?.type ?? 'none';
    const frames = tr?.frames ?? 0;
    const direction = tr?.direction ?? 'left';
    const offset = tr?.audio_offset ?? 0;
    const fade = tr?.audio_crossfade ?? 0;
    const bypassed = tr?.bypass === true;

    this.typeSelect.value = trType;
    this.typeSelect.disabled = readOnly;
    this.framesInput.value = String(frames);
    markCommittedNumberInput(this.framesInput, String(frames));
    this.framesInput.disabled = readOnly || trType === 'none';
    this.framesField.hidden = trType === 'none';
    this.presetsRow.hidden = trType === 'none';
    for (const [n, btn] of this.presetButtons) {
      btn.setAttribute('aria-pressed', String(frames === n));
      btn.disabled = readOnly;
    }
    this.directionSelect.value = direction;
    this.directionSelect.disabled = readOnly;
    this.directionField.hidden = trType !== 'wipe';

    this.audioOffsetInput.value = String(offset);
    markCommittedNumberInput(this.audioOffsetInput, String(offset));
    this.audioOffsetInput.disabled = readOnly;
    this.audioCrossfadeInput.value = String(fade);
    markCommittedNumberInput(this.audioCrossfadeInput, String(fade));
    this.audioCrossfadeInput.disabled = readOnly;

    if (offset < 0) {
      setText(this.splitTag, `J-cut (${offset}f)`);
      this.splitTag.hidden = false;
    } else if (offset > 0) {
      setText(this.splitTag, `L-cut (+${offset}f)`);
      this.splitTag.hidden = false;
    } else {
      this.splitTag.hidden = true;
    }

    const badge = model.cutTransitionBadgeLabel(tr);
    setText(this.badgeEl, badge);
    this.badgeEl.hidden = !badge;
    this.badgeEl.className = `h3cb-badge ${bypassed ? 'muted' : ''}`.trim();

    this.bypassButton.hidden = !tr;
    this.bypassButton.disabled = readOnly || !tr;
    this.bypassButton.setAttribute('aria-pressed', String(bypassed));
    setText(this.bypassButton, bypassed ? 'Bypassed' : 'Bypass');
    this.removeButton.hidden = !tr;
    this.removeButton.disabled = readOnly || !tr;

    this.panel.classList.toggle('problem', Boolean(problem));
    this.stateEl.classList.toggle('problem', Boolean(problem));
    if (problem) {
      setText(this.stateEl, problem);
    } else if (!tr) {
      setText(this.stateEl, 'Hard cut — add a CPU dissolve, dip, wipe, or J/L audio split edit (zero GPU jobs).');
    } else if (bypassed) {
      setText(this.stateEl, 'Bypassed — full video plays the untouched cut while keeping settings saved.');
    } else {
      setText(this.stateEl, 'Evaluated on CPU during export with zero GPU jobs and unchanged timeline duration.');
    }
    this.bypassBridgeBtn.hidden = !hasConflict || readOnly;
  }
}

