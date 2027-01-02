// Per-clip primary color grading, 3D LUT picker, and sequence Look LUT inspector panel.
// Zero ComfyUI imports: pure DOM + timeline model so it runs cleanly in both browsers and Node tests.
import * as model from './h3c_timeline_model.mjs?v=8d5e03757ae6';
import {
  DEFAULT_COLOR_GRADE,
  COLOR_GRADE_SCALAR_RANGES,
  COLOR_GRADE_RGB_RANGES,
  normalizeColorGrade,
  isColorGradeActive,
  normalizeLookLut,
} from './h3c_color_grade.mjs?v=97d2bdafdae5';
import { setText } from './h3c_dom.mjs?v=59dbfd6fe908';
import { icon } from './h3c_icons.mjs?v=9c4c93a4ede6';

const STYLE_ID = 'h3c-color-inspector-style';
const LUT_LIST_ENDPOINT = '/h3c/api/v1/luts';
const MAX_LUT_UPLOAD_BYTES = 16 * 1024 * 1024;

const PRIMARY_CONTROLS = [
  { key: 'exposure', label: 'Exposure', min: COLOR_GRADE_SCALAR_RANGES.exposure[0], max: COLOR_GRADE_SCALAR_RANGES.exposure[1], step: 0.05, def: DEFAULT_COLOR_GRADE.exposure, format: (v) => `${v >= 0 ? '+' : ''}${v.toFixed(2)} EV` },
  { key: 'contrast', label: 'Contrast', min: COLOR_GRADE_SCALAR_RANGES.contrast[0], max: COLOR_GRADE_SCALAR_RANGES.contrast[1], step: 0.02, def: DEFAULT_COLOR_GRADE.contrast, format: (v) => v.toFixed(2) },
  { key: 'saturation', label: 'Saturation', min: COLOR_GRADE_SCALAR_RANGES.saturation[0], max: COLOR_GRADE_SCALAR_RANGES.saturation[1], step: 0.02, def: DEFAULT_COLOR_GRADE.saturation, format: (v) => v.toFixed(2) },
  { key: 'temperature', label: 'Temperature', min: COLOR_GRADE_SCALAR_RANGES.temperature[0], max: COLOR_GRADE_SCALAR_RANGES.temperature[1], step: 0.02, def: DEFAULT_COLOR_GRADE.temperature, format: (v) => `${v >= 0 ? '+' : ''}${v.toFixed(2)}` },
  { key: 'tint', label: 'Tint', min: COLOR_GRADE_SCALAR_RANGES.tint[0], max: COLOR_GRADE_SCALAR_RANGES.tint[1], step: 0.02, def: DEFAULT_COLOR_GRADE.tint, format: (v) => `${v >= 0 ? '+' : ''}${v.toFixed(2)}` },
];

const RGB_GROUPS = [
  { key: 'lift', label: 'Lift', subtitle: 'Shadows', min: COLOR_GRADE_RGB_RANGES.lift[0], max: COLOR_GRADE_RGB_RANGES.lift[1], step: 0.01, def: 0.0 },
  { key: 'gamma', label: 'Gamma', subtitle: 'Midtones', min: COLOR_GRADE_RGB_RANGES.gamma[0], max: COLOR_GRADE_RGB_RANGES.gamma[1], step: 0.02, def: 1.0 },
  { key: 'gain', label: 'Gain', subtitle: 'Highlights', min: COLOR_GRADE_RGB_RANGES.gain[0], max: COLOR_GRADE_RGB_RANGES.gain[1], step: 0.02, def: 1.0 },
];

const CHANNELS = [
  { index: 0, code: 'R', name: 'Red', cls: 'h3cc-ch-r' },
  { index: 1, code: 'G', name: 'Green', cls: 'h3cc-ch-g' },
  { index: 2, code: 'B', name: 'Blue', cls: 'h3cc-ch-b' },
];

function ensureStyle() {
  if (typeof document === 'undefined' || !document.head || document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = `
.h3cc-panel { display: flex; flex-direction: column; gap: 10px; min-width: 0; }
.h3cc-toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; padding-bottom: 6px; border-bottom: 1px solid var(--h3c-border, currentColor); }
.h3cc-toolbar-spacer { flex: 1 1 auto; }
.h3cc-btn { display: inline-flex; align-items: center; gap: 5px; min-height: 28px; padding: 4px 9px; border-radius: 6px; border: 1px solid var(--h3c-border, currentColor); background: var(--h3c-surface-alt, transparent); color: inherit; font: inherit; font-size: 12px; cursor: pointer; }
.h3cc-btn:hover:not(:disabled) { border-color: var(--h3c-accent, currentColor); }
.h3cc-btn:focus-visible { outline: 2px solid var(--h3c-focus-ring, currentColor); outline-offset: 2px; }
.h3cc-btn:disabled { opacity: 0.48; cursor: not-allowed; }
.h3cc-btn[aria-pressed="true"] { border-color: var(--h3c-accent, currentColor); background: var(--h3c-accent-soft, transparent); font-weight: 600; }
.h3cc-section { display: flex; flex-direction: column; gap: 6px; padding: 8px 0; border-top: 1px solid var(--h3c-border-subtle, var(--h3c-border, currentColor)); }
.h3cc-section:first-of-type { border-top: 0; padding-top: 0; }
.h3cc-section-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 4px 6px; font-size: 11px; font-weight: 600; letter-spacing: 0.04em; text-transform: uppercase; opacity: 0.85; min-width: 0; }
.h3cc-section-head > span:first-child { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.h3cc-section-actions { display: inline-flex; align-items: center; gap: 4px; flex-shrink: 0; margin-left: auto; }
.h3cc-section-head .h3cc-btn { text-transform: none; letter-spacing: normal; min-height: var(--h3c-target-min, 24px); padding: 2px 6px; gap: 4px; font-size: 11px; white-space: nowrap; }
.h3cc-section-head .h3cc-btn svg { width: 13px; height: 13px; flex-shrink: 0; }
.h3cc-file-input { display: none; }
.h3cc-slider-row { display: grid; grid-template-columns: 88px minmax(0, 1fr) 58px; align-items: center; gap: 8px; font-size: 12px; }
.h3cc-slider-row label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.h3cc-slider-row input[type="range"] { width: 100%; min-width: 0; margin: 0; accent-color: var(--h3c-accent, currentColor); }
.h3cc-slider-row output { text-align: right; font-variant-numeric: tabular-nums; font-size: 11px; opacity: 0.85; }
.h3cc-rgb-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 8px; }
.h3cc-rgb-card { display: flex; flex-direction: column; gap: 5px; padding: 8px; border-radius: 7px; border: 1px solid var(--h3c-border-subtle, var(--h3c-border, currentColor)); background: var(--h3c-surface-alt, transparent); }
.h3cc-rgb-head { display: flex; align-items: center; justify-content: space-between; gap: 4px; font-size: 12px; font-weight: 600; }
.h3cc-rgb-sub { font-size: 11px; font-weight: 400; opacity: 0.72; }
.h3cc-rgb-reset { padding: 2px 6px; font-size: 11px; min-height: 22px; }
.h3cc-rgb-row { display: grid; grid-template-columns: 16px minmax(0, 1fr) 40px; align-items: center; gap: 6px; font-size: 11px; }
.h3cc-rgb-row input[type="range"] { width: 100%; min-width: 0; margin: 0; }
.h3cc-rgb-row output { text-align: right; font-variant-numeric: tabular-nums; opacity: 0.85; }
.h3cc-lut-row { display: flex; align-items: center; gap: 6px; }
.h3cc-lut-select { flex: 1 1 auto; min-width: 0; min-height: 30px; padding: 4px 8px; border-radius: 6px; border: 1px solid var(--h3c-border, currentColor); background: var(--h3c-surface-alt, transparent); color: inherit; font: inherit; font-size: 12px; }
.h3cc-lut-select:focus-visible { outline: 2px solid var(--h3c-focus-ring, currentColor); outline-offset: 2px; }
.h3cc-note { font-size: 11px; opacity: 0.76; margin: 0; }
.h3cc-note.is-error { color: var(--h3c-danger, currentColor); opacity: 1; }
.h3cc-bypass-banner { font-size: 12px; padding: 6px 8px; border-radius: 6px; border: 1px dashed var(--h3c-border, currentColor); opacity: 0.85; }
`;
  document.head.append(style);
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

export class ColorInspector {
  constructor(editor, { fetchImpl = null, instanceId = '0' } = {}) {
    ensureStyle();
    this.editor = editor;
    this.fetchImpl = fetchImpl;
    this.instanceId = String(instanceId || editor?.instanceId || '0');
    this.root = el('div', 'h3cc-panel');
    this.root.dataset.role = 'color-inspector';

    this._copiedGrade = null;
    this._availableLuts = [];
    this._lutsLoaded = false;
    this._lutsLoading = false;
    this._lutUploading = false;
    this._lutStatus = '';
    this._lutError = '';
    this._primaryInputs = {};
    this._primaryOutputs = {};
    this._rgbInputs = {};
    this._rgbOutputs = {};
    this._rgbResetButtons = {};
    this._locked = false;
    this._dragSnapshotActive = false;
    this._lastSelectedClipId = null;

    this._buildDom();
  }

  _buildDom() {
    // Top action bar: Bypass, Copy, Paste, Reset.
    const toolbar = el('div', 'h3cc-toolbar');
    toolbar.setAttribute('role', 'toolbar');
    toolbar.setAttribute('aria-label', 'Color grading actions');

    this.bypassButton = el('button', 'h3cc-btn');
    this.bypassButton.type = 'button';
    this.bypassButton.setAttribute('aria-pressed', 'false');
    this.bypassButton.title = 'Temporarily bypass this clip color grade in preview and export';
    this.bypassButton.append(icon('eye'), el('span', null, 'Bypass'));
    this.bypassButton.addEventListener('click', () => this._toggleBypass());

    this.copyButton = el('button', 'h3cc-btn', 'Copy grade');
    this.copyButton.type = 'button';
    this.copyButton.title = 'Copy this clip color grade settings';
    this.copyButton.addEventListener('click', () => this.copyCurrentGrade());

    this.pasteButton = el('button', 'h3cc-btn', 'Paste grade');
    this.pasteButton.type = 'button';
    this.pasteButton.disabled = true;
    this.pasteButton.title = 'Paste copied color grade settings onto this clip';
    this.pasteButton.addEventListener('click', () => this.pasteCopiedGrade());

    this.resetButton = el('button', 'h3cc-btn', 'Reset');
    this.resetButton.type = 'button';
    this.resetButton.title = 'Reset this clip color grade to neutral defaults';
    this.resetButton.addEventListener('click', () => this.resetCurrentGrade());

    toolbar.append(
      this.bypassButton,
      el('span', 'h3cc-toolbar-spacer'),
      this.copyButton,
      this.pasteButton,
      this.resetButton,
    );

    this.bypassBanner = el('div', 'h3cc-bypass-banner', 'Color grade is bypassed for this clip.');
    this.bypassBanner.hidden = true;

    // Primary sliders section.
    const primarySection = el('section', 'h3cc-section');
    primarySection.setAttribute('aria-label', 'Primary color adjustments');
    primarySection.append(el('div', 'h3cc-section-head', 'Primary'));

    for (const spec of PRIMARY_CONTROLS) {
      const row = el('div', 'h3cc-slider-row');
      const inputId = `h3cc-${spec.key}-${this.instanceId}`;
      const label = el('label', null, spec.label);
      label.setAttribute('for', inputId);

      const input = document.createElement('input');
      input.type = 'range';
      input.id = inputId;
      input.min = String(spec.min);
      input.max = String(spec.max);
      input.step = String(spec.step);
      input.value = String(spec.def);
      input.dataset.gradeField = spec.key;

      const out = el('output', null, spec.format(spec.def));
      out.setAttribute('for', inputId);

      input.addEventListener('input', () => {
        const val = Number(input.value);
        setText(out, spec.format(val));
        this._applyClipPatch({ [spec.key]: val }, { commit: false });
      });
      input.addEventListener('change', () => {
        const val = Number(input.value);
        setText(out, spec.format(val));
        this._applyClipPatch({ [spec.key]: val }, { commit: true });
      });
      input.addEventListener('dblclick', () => {
        if (input.disabled) return;
        input.value = String(spec.def);
        setText(out, spec.format(spec.def));
        this._applyClipPatch({ [spec.key]: spec.def }, { commit: true });
      });

      this._primaryInputs[spec.key] = input;
      this._primaryOutputs[spec.key] = out;
      row.append(label, input, out);
      primarySection.append(row);
    }

    // Lift / Gamma / Gain RGB section.
    const balanceSection = el('section', 'h3cc-section');
    balanceSection.setAttribute('aria-label', 'Color balance');
    balanceSection.append(el('div', 'h3cc-section-head', 'Color balance'));
    const rgbGrid = el('div', 'h3cc-rgb-grid');

    for (const group of RGB_GROUPS) {
      const card = el('div', 'h3cc-rgb-card');
      const head = el('div', 'h3cc-rgb-head');
      const titleWrap = el('span');
      titleWrap.append(
        document.createTextNode(`${group.label} `),
        el('span', 'h3cc-rgb-sub', group.subtitle),
      );
      const resetBtn = el('button', 'h3cc-btn h3cc-rgb-reset', 'Reset');
      resetBtn.type = 'button';
      resetBtn.setAttribute('aria-label', `Reset ${group.label}`);
      resetBtn.title = `Reset ${group.label} (${group.subtitle}) to neutral`;
      resetBtn.addEventListener('click', () => {
        const neutral = [group.def, group.def, group.def];
        this._applyClipPatch({ [group.key]: neutral }, { commit: true });
      });
      this._rgbResetButtons[group.key] = resetBtn;
      head.append(titleWrap, resetBtn);
      card.append(head);

      this._rgbInputs[group.key] = [];
      this._rgbOutputs[group.key] = [];

      for (const ch of CHANNELS) {
        const row = el('div', `h3cc-rgb-row ${ch.cls}`);
        const inputId = `h3cc-${group.key}-${ch.code.toLowerCase()}-${this.instanceId}`;
        const label = el('label', null, ch.code);
        label.setAttribute('for', inputId);
        label.title = `${group.label} ${ch.name}`;

        const input = document.createElement('input');
        input.type = 'range';
        input.id = inputId;
        input.min = String(group.min);
        input.max = String(group.max);
        input.step = String(group.step);
        input.value = String(group.def);
        input.setAttribute('aria-label', `${group.label} ${ch.name}`);
        input.dataset.gradeGroup = group.key;
        input.dataset.gradeChannel = String(ch.index);

        const out = el('output', null, group.def.toFixed(2));
        out.setAttribute('for', inputId);

        const readTriple = () => this._rgbInputs[group.key].map((elInput) => Number(elInput.value));

        input.addEventListener('input', () => {
          setText(out, Number(input.value).toFixed(2));
          this._applyClipPatch({ [group.key]: readTriple() }, { commit: false });
        });
        input.addEventListener('change', () => {
          setText(out, Number(input.value).toFixed(2));
          this._applyClipPatch({ [group.key]: readTriple() }, { commit: true });
        });
        input.addEventListener('dblclick', () => {
          if (input.disabled) return;
          input.value = String(group.def);
          setText(out, group.def.toFixed(2));
          this._applyClipPatch({ [group.key]: readTriple() }, { commit: true });
        });

        this._rgbInputs[group.key].push(input);
        this._rgbOutputs[group.key].push(out);
        row.append(label, input, out);
        card.append(row);
      }

      rgbGrid.append(card);
    }
    balanceSection.append(rgbGrid);

    // Clip 3D LUT section.
    const lutSection = el('section', 'h3cc-section');
    lutSection.setAttribute('aria-label', 'Clip 3D LUT');
    const lutHead = el('div', 'h3cc-section-head');
    lutHead.append(el('span', null, 'Clip 3D LUT (.cube)'));

    const lutActions = el('div', 'h3cc-section-actions');
    this.uploadLutInput = document.createElement('input');
    this.uploadLutInput.type = 'file';
    this.uploadLutInput.accept = '.cube';
    this.uploadLutInput.className = 'h3cc-file-input';
    this.uploadLutInput.setAttribute('aria-label', 'Upload .cube LUT file');
    this.uploadLutInput.addEventListener('change', () => {
      const file = this.uploadLutInput.files?.[0] ?? null;
      this.uploadLutInput.value = '';
      if (file) void this.uploadLutFile(file);
    });

    this.uploadLutButton = el('button', 'h3cc-btn');
    this.uploadLutButton.type = 'button';
    this.uploadLutButton.title = 'Upload a .cube LUT file into the Studio LUT library';
    this.uploadLutButton.append(icon('upload'), el('span', null, 'Upload .cube'));
    this.uploadLutButton.addEventListener('click', () => {
      if (this.uploadLutButton.disabled) return;
      this.uploadLutInput.click();
    });

    this.refreshLutsButton = el('button', 'h3cc-btn', 'Refresh');
    this.refreshLutsButton.type = 'button';
    this.refreshLutsButton.title = 'Rescan the LUT directory for .cube files';
    this.refreshLutsButton.addEventListener('click', () => {
      void this.loadLuts({ force: true }).then(() => this._notifyLutsRefreshed());
    });
    lutActions.append(this.uploadLutButton, this.refreshLutsButton);
    lutHead.append(lutActions, this.uploadLutInput);
    lutSection.append(lutHead);

    const clipLutRow = el('div', 'h3cc-lut-row');
    const clipLutId = `h3cc-clip-lut-${this.instanceId}`;
    const clipLutLabel = el('label', null, 'LUT');
    clipLutLabel.setAttribute('for', clipLutId);
    this.clipLutSelect = el('select', 'h3cc-lut-select');
    this.clipLutSelect.id = clipLutId;
    this.clipLutSelect.setAttribute('aria-label', 'Clip 3D LUT');
    this.clipLutSelect.addEventListener('change', () => {
      const value = this.clipLutSelect.value || null;
      this._applyClipPatch({ lut_name: value }, { commit: true });
    });
    clipLutRow.append(clipLutLabel, this.clipLutSelect);
    lutSection.append(clipLutRow);

    const clipLutIntRow = el('div', 'h3cc-slider-row');
    const clipLutIntId = `h3cc-clip-lut-intensity-${this.instanceId}`;
    const clipLutIntLabel = el('label', null, 'LUT Intensity');
    clipLutIntLabel.setAttribute('for', clipLutIntId);
    this.clipLutIntensityInput = document.createElement('input');
    this.clipLutIntensityInput.type = 'range';
    this.clipLutIntensityInput.id = clipLutIntId;
    this.clipLutIntensityInput.min = '0';
    this.clipLutIntensityInput.max = '1';
    this.clipLutIntensityInput.step = '0.01';
    this.clipLutIntensityInput.value = '1';
    this.clipLutIntensityOutput = el('output', null, '100%');
    this.clipLutIntensityOutput.setAttribute('for', clipLutIntId);
    this.clipLutIntensityInput.addEventListener('input', () => {
      const val = Number(this.clipLutIntensityInput.value);
      setText(this.clipLutIntensityOutput, `${Math.round(val * 100)}%`);
      this._applyClipPatch({ lut_intensity: val }, { commit: false });
    });
    this.clipLutIntensityInput.addEventListener('change', () => {
      const val = Number(this.clipLutIntensityInput.value);
      setText(this.clipLutIntensityOutput, `${Math.round(val * 100)}%`);
      this._applyClipPatch({ lut_intensity: val }, { commit: true });
    });
    this.clipLutIntensityInput.addEventListener('dblclick', () => {
      if (this.clipLutIntensityInput.disabled) return;
      this.clipLutIntensityInput.value = '1';
      setText(this.clipLutIntensityOutput, '100%');
      this._applyClipPatch({ lut_intensity: 1 }, { commit: true });
    });
    clipLutIntRow.append(clipLutIntLabel, this.clipLutIntensityInput, this.clipLutIntensityOutput);
    lutSection.append(clipLutIntRow);

    this.lutHintEl = el('p', 'h3cc-note', 'Double-click any LUT slider to reset to 100%.');
    lutSection.append(this.lutHintEl);

    this.lutNoteEl = el('p', 'h3cc-note', '');
    this.lutNoteEl.setAttribute('role', 'status');
    this.lutNoteEl.setAttribute('aria-live', 'polite');
    this.lutNoteEl.hidden = true;
    lutSection.append(this.lutNoteEl);

    // Sequence Look LUT section.
    const lookSection = el('section', 'h3cc-section');
    lookSection.setAttribute('aria-label', 'Sequence Look LUT');
    const lookHead = el('div', 'h3cc-section-head');
    lookHead.append(el('span', null, 'Sequence Look LUT'));
    this.lookBypassButton = el('button', 'h3cc-btn');
    this.lookBypassButton.type = 'button';
    this.lookBypassButton.setAttribute('aria-pressed', 'false');
    this.lookBypassButton.title = 'Temporarily bypass the Sequence Look LUT in preview and export';
    this.lookBypassButton.append(icon('eye'), el('span', null, 'Bypass'));
    this.lookBypassButton.addEventListener('click', () => this._toggleLookBypass());
    lookHead.append(this.lookBypassButton);
    lookSection.append(lookHead);

    this.lookBypassBanner = el('div', 'h3cc-bypass-banner', 'Sequence Look LUT is bypassed.');
    this.lookBypassBanner.hidden = true;
    lookSection.append(this.lookBypassBanner);

    const lookRow = el('div', 'h3cc-lut-row');
    const lookId = `h3cc-look-lut-${this.instanceId}`;
    const lookLabel = el('label', null, 'Look');
    lookLabel.setAttribute('for', lookId);
    this.lookLutSelect = el('select', 'h3cc-lut-select');
    this.lookLutSelect.id = lookId;
    this.lookLutSelect.setAttribute('aria-label', 'Sequence Look LUT');
    this.lookLutSelect.addEventListener('change', () => {
      const name = this.lookLutSelect.value || null;
      const intensity = Number(this.lookLutIntensityInput.value);
      this._applyLookLut({ lut_name: name, lut_intensity: intensity, enabled: this._currentLookEnabled() }, { commit: true });
    });
    lookRow.append(lookLabel, this.lookLutSelect);
    lookSection.append(lookRow);

    const lookIntRow = el('div', 'h3cc-slider-row');
    const lookIntId = `h3cc-look-lut-intensity-${this.instanceId}`;
    const lookIntLabel = el('label', null, 'Look Intensity');
    lookIntLabel.setAttribute('for', lookIntId);
    this.lookLutIntensityInput = document.createElement('input');
    this.lookLutIntensityInput.type = 'range';
    this.lookLutIntensityInput.id = lookIntId;
    this.lookLutIntensityInput.min = '0';
    this.lookLutIntensityInput.max = '1';
    this.lookLutIntensityInput.step = '0.01';
    this.lookLutIntensityInput.value = '1';
    this.lookLutIntensityOutput = el('output', null, '100%');
    this.lookLutIntensityOutput.setAttribute('for', lookIntId);
    this.lookLutIntensityInput.addEventListener('input', () => {
      const val = Number(this.lookLutIntensityInput.value);
      setText(this.lookLutIntensityOutput, `${Math.round(val * 100)}%`);
      const name = this.lookLutSelect.value || null;
      this._applyLookLut({ lut_name: name, lut_intensity: val, enabled: this._currentLookEnabled() }, { commit: false });
    });
    this.lookLutIntensityInput.addEventListener('change', () => {
      const val = Number(this.lookLutIntensityInput.value);
      setText(this.lookLutIntensityOutput, `${Math.round(val * 100)}%`);
      const name = this.lookLutSelect.value || null;
      this._applyLookLut({ lut_name: name, lut_intensity: val, enabled: this._currentLookEnabled() }, { commit: true });
    });
    this.lookLutIntensityInput.addEventListener('dblclick', () => {
      if (this.lookLutIntensityInput.disabled) return;
      this.lookLutIntensityInput.value = '1';
      setText(this.lookLutIntensityOutput, '100%');
      const name = this.lookLutSelect.value || null;
      this._applyLookLut({ lut_name: name, lut_intensity: 1, enabled: this._currentLookEnabled() }, { commit: true });
    });
    lookIntRow.append(lookIntLabel, this.lookLutIntensityInput, this.lookLutIntensityOutput);
    lookSection.append(lookIntRow);

    this.root.append(toolbar, this.bypassBanner, primarySection, balanceSection, lutSection, lookSection);
  }

  _selectedClip() {
    const editor = this.editor;
    if (!editor?.state?.boxes?.length) return null;
    const idx = Number.isInteger(editor.selected) ? editor.selected : 0;
    const clip = editor.state.boxes[idx] ?? null;
    return clip ? { clip, index: idx } : null;
  }

  _syncLutButtons() {
    this.refreshLutsButton.disabled = this._lutsLoading || this._lutUploading;
    if (this._lutsLoading) {
      this.refreshLutsButton.setAttribute('aria-busy', 'true');
    } else {
      this.refreshLutsButton.removeAttribute('aria-busy');
    }
    setText(this.refreshLutsButton, this._lutsLoading ? 'Refreshing…' : 'Refresh');

    this.uploadLutButton.disabled = this._locked || this._lutUploading;
    if (this._lutUploading) {
      this.uploadLutButton.setAttribute('aria-busy', 'true');
    } else {
      this.uploadLutButton.removeAttribute('aria-busy');
    }
  }

  async loadLuts({ force = false } = {}) {
    if (this._lutsLoading) return this._availableLuts;
    if (this._lutsLoaded && !force) return this._availableLuts;
    const fetchFn = this.fetchImpl ?? (typeof fetch === 'function' ? fetch.bind(globalThis) : null);
    if (!fetchFn) {
      this._lutsLoaded = true;
      this._syncLutOptions();
      return this._availableLuts;
    }
    this._lutsLoading = true;
    this._lutError = '';
    this._syncLutButtons();
    try {
      const resp = await fetchFn(LUT_LIST_ENDPOINT, { headers: { Accept: 'application/json' } });
      if (!resp.ok) {
        this._lutError = `Could not load LUT list (${resp.status}).`;
      } else {
        const data = await resp.json();
        const items = Array.isArray(data?.luts) ? data.luts : [];
        this._availableLuts = items
          .filter((item) => item && typeof item.name === 'string' && item.name.trim())
          .map((item) => ({
            name: item.name,
            title: item.title || item.name,
            kind: item.kind || '3d',
            size: item.size || 0,
          }));
      }
      this._lutsLoaded = true;
    } catch {
      this._lutError = 'Could not reach the LUT library.';
      this._lutsLoaded = true;
    } finally {
      this._lutsLoading = false;
      this._syncLutButtons();
      this._syncLutOptions();
    }
    return this._availableLuts;
  }

  async uploadLutFile(file) {
    if (this._locked || this._lutUploading || !file) return null;
    const name = String(file.name || '').trim();
    if (!name || !name.toLowerCase().endsWith('.cube')) {
      this._lutError = 'Only .cube LUT files can be uploaded.';
      this._syncLutOptions();
      return null;
    }
    if (Number.isFinite(file.size) && file.size === 0) {
      this._lutError = 'Selected .cube file is empty.';
      this._syncLutOptions();
      return null;
    }
    if (Number.isFinite(file.size) && file.size > MAX_LUT_UPLOAD_BYTES) {
      this._lutError = 'LUT file exceeds the 16 MiB upload limit.';
      this._syncLutOptions();
      return null;
    }
    const fetchFn = this.fetchImpl ?? (typeof fetch === 'function' ? fetch.bind(globalThis) : null);
    if (!fetchFn) {
      this._lutError = 'LUT upload is unavailable in this environment.';
      this._syncLutOptions();
      return null;
    }
    this._lutUploading = true;
    this._lutError = '';
    this._lutStatus = `Uploading ${name}…`;
    this._syncLutButtons();
    this._syncLutOptions();
    let uploaded = null;
    let shouldRefresh = false;
    try {
      const form = new FormData();
      form.append('file', file, name);
      const resp = await fetchFn(LUT_LIST_ENDPOINT, {
        method: 'POST',
        body: form,
        headers: { Accept: 'application/json' },
      });
      const data = await resp.json().catch(() => null);
      if (!resp.ok) {
        this._lutError = data?.error?.message || `Could not upload LUT (${resp.status}).`;
      } else {
        uploaded = data?.lut ?? data;
        shouldRefresh = true;
      }
    } catch {
      this._lutError = 'Could not upload LUT file.';
    } finally {
      this._lutUploading = false;
      this._lutStatus = '';
      this._syncLutButtons();
      this._syncLutOptions();
    }
    if (shouldRefresh) {
      await this.loadLuts({ force: true });
      this._notifyLutsRefreshed();
    }
    return uploaded;
  }

  setAvailableLuts(luts) {
    this._availableLuts = Array.isArray(luts)
      ? luts.map((item) => (typeof item === 'string' ? { name: item, title: item } : item))
      : [];
    this._lutsLoaded = true;
    this._lutError = '';
    this._syncLutOptions();
  }

  _populateSelect(selectEl, currentName) {
    const prev = currentName || '';
    selectEl.replaceChildren();
    const noneOpt = document.createElement('option');
    noneOpt.value = '';
    noneOpt.textContent = 'None';
    selectEl.append(noneOpt);

    const seen = new Set();
    for (const item of this._availableLuts) {
      if (seen.has(item.name)) continue;
      seen.add(item.name);
      const opt = document.createElement('option');
      opt.value = item.name;
      opt.textContent = item.title && item.title !== item.name ? `${item.title} (${item.name})` : item.name;
      selectEl.append(opt);
    }
    if (prev && !seen.has(prev)) {
      const missingOpt = document.createElement('option');
      missingOpt.value = prev;
      missingOpt.textContent = `${prev} (unavailable)`;
      selectEl.append(missingOpt);
    }
    selectEl.value = prev;
  }

  _syncLutOptions() {
    const sel = this._selectedClip();
    const grade = sel ? model.clipColorGrade(this.editor.state, sel.index) : { ...DEFAULT_COLOR_GRADE };
    const look = normalizeLookLut(this.editor?.state?.look_lut);
    this._populateSelect(this.clipLutSelect, grade.lut_name || '');
    this._populateSelect(this.lookLutSelect, look?.lut_name || '');

    if (this._lutError) {
      setText(this.lutNoteEl, this._lutError);
      this.lutNoteEl.classList.add('is-error');
      this.lutNoteEl.hidden = false;
    } else if (this._lutStatus) {
      setText(this.lutNoteEl, this._lutStatus);
      this.lutNoteEl.classList.remove('is-error');
      this.lutNoteEl.hidden = false;
    } else if (this._lutsLoaded && this._availableLuts.length === 0) {
      setText(this.lutNoteEl, 'No .cube LUTs found yet. Click Upload .cube or add files to the Studio luts directory.');
      this.lutNoteEl.classList.remove('is-error');
      this.lutNoteEl.hidden = false;
    } else {
      setText(this.lutNoteEl, '');
      this.lutNoteEl.classList.remove('is-error');
      this.lutNoteEl.hidden = true;
    }
  }

  _currentLookEnabled() {
    const look = normalizeLookLut(this.editor?.state?.look_lut);
    return look ? look.enabled !== false : true;
  }

  _toggleLookBypass() {
    if (this._locked) return;
    const look = normalizeLookLut(this.editor?.state?.look_lut);
    if (!look) return;
    this._applyLookLut({ ...look, enabled: !look.enabled }, { commit: true });
  }

  _toggleBypass() {
    if (this._locked) return;
    const sel = this._selectedClip();
    if (!sel) return;
    const current = model.clipColorGrade(this.editor.state, sel.index);
    const nextEnabled = !current.enabled;
    this._applyClipPatch({ enabled: nextEnabled }, { commit: true });
  }

  copyCurrentGrade() {
    const sel = this._selectedClip();
    if (!sel) return null;
    const current = model.clipColorGrade(this.editor.state, sel.index);
    this._copiedGrade = normalizeColorGrade(current);
    this.pasteButton.disabled = this._locked || !this._copiedGrade;
    return this._copiedGrade;
  }

  pasteCopiedGrade() {
    if (this._locked || !this._copiedGrade) return false;
    return this._applyClipPatch({ ...this._copiedGrade }, { commit: true });
  }

  resetCurrentGrade() {
    if (this._locked) return false;
    const sel = this._selectedClip();
    if (!sel) return false;
    if (this.editor?.guardTrackLock && !this.editor.guardTrackLock(sel.clip)) return false;
    this._dragSnapshotActive = false;
    this.editor?.host?.undoStep?.();
    model.resetClipColorGrade(this.editor.state, sel.index);
    this._notifyLiveGrade(sel.clip.id, null);
    this.editor?.commit?.(false);
    this.editor?.host?.undoStep?.();
    this.render({ locked: this._locked });
    return true;
  }

  _applyClipPatch(patch, { commit = false } = {}) {
    if (this._locked) return false;
    const sel = this._selectedClip();
    if (!sel) return false;
    if (this.editor?.guardTrackLock && !this.editor.guardTrackLock(sel.clip)) return false;
    if (!commit) {
      if (!this._dragSnapshotActive) {
        this.editor?.host?.undoStep?.();
        this._dragSnapshotActive = true;
      }
    } else if (!this._dragSnapshotActive) {
      this.editor?.host?.undoStep?.();
    }
    const updated = model.setClipColorGrade(this.editor.state, sel.index, patch);
    const effective = updated ?? { ...DEFAULT_COLOR_GRADE };
    this._notifyLiveGrade(sel.clip.id, commit ? updated : effective);
    if (commit) {
      this._dragSnapshotActive = false;
      this.editor?.commit?.(false);
      this.editor?.host?.undoStep?.();
      this.render({ locked: this._locked });
    } else {
      this._syncBypassAndButtons(effective);
    }
    return true;
  }

  _applyLookLut(patch, { commit = false } = {}) {
    if (this._locked) return false;
    if (!this.editor?.state) return false;
    if (!commit) {
      if (!this._dragSnapshotActive) {
        this.editor?.host?.undoStep?.();
        this._dragSnapshotActive = true;
      }
    } else if (!this._dragSnapshotActive) {
      this.editor?.host?.undoStep?.();
    }
    const updated = model.setSequenceLookLut(this.editor.state, patch);
    this._notifyLiveLookLut(updated);
    if (commit) {
      this._dragSnapshotActive = false;
      this.editor?.commit?.(false);
      this.editor?.host?.undoStep?.();
      this.render({ locked: this._locked });
    }
    return true;
  }

  _notifyLutsRefreshed() {
    this.editor?.host?.onLutsRefreshed?.();
    if (typeof CustomEvent === 'function' && this.editor?.root?.dispatchEvent) {
      this.editor.root.dispatchEvent(new CustomEvent('h3c-luts-refreshed', { bubbles: true }));
    }
  }

  _notifyLiveGrade(clipId, grade) {
    this.editor?.host?.onColorGradePreview?.({ clipId, grade });
    if (typeof CustomEvent === 'function' && this.editor?.root?.dispatchEvent) {
      this.editor.root.dispatchEvent(new CustomEvent('h3c-color-grade-preview', {
        bubbles: true,
        detail: { clipId, grade },
      }));
    }
  }

  _notifyLiveLookLut(lookLut) {
    this.editor?.host?.onLookLutPreview?.({ lookLut });
    if (typeof CustomEvent === 'function' && this.editor?.root?.dispatchEvent) {
      this.editor.root.dispatchEvent(new CustomEvent('h3c-look-lut-preview', {
        bubbles: true,
        detail: { lookLut },
      }));
    }
  }

  _syncBypassAndButtons(grade) {
    const effective = grade ?? DEFAULT_COLOR_GRADE;
    const bypassed = effective.enabled === false;
    this.bypassButton.setAttribute('aria-pressed', String(bypassed));
    this.bypassBanner.hidden = !bypassed;
    const hasGrade = isColorGradeActive({ ...effective, enabled: true }) || bypassed;
    this.resetButton.disabled = this._locked || !hasGrade;
    this.pasteButton.disabled = this._locked || !this._copiedGrade;
    this.clipLutIntensityInput.disabled = this._locked || !effective.lut_name;
  }

  onTabActivated() {
    if (!this._lutsLoaded) void this.loadLuts();
  }

  render({ locked = false } = {}) {
    this._locked = Boolean(locked);
    const sel = this._selectedClip();
    const selId = sel?.clip?.id ?? null;
    if (selId !== this._lastSelectedClipId) {
      this._dragSnapshotActive = false;
      this._lastSelectedClipId = selId;
    }
    const grade = sel ? model.clipColorGrade(this.editor.state, sel.index) : { ...DEFAULT_COLOR_GRADE };
    const look = normalizeLookLut(this.editor?.state?.look_lut);
    const disabled = this._locked || !sel;

    this.bypassButton.disabled = disabled;
    this.copyButton.disabled = !sel;
    this.pasteButton.disabled = disabled || !this._copiedGrade;

    for (const spec of PRIMARY_CONTROLS) {
      const input = this._primaryInputs[spec.key];
      const out = this._primaryOutputs[spec.key];
      const val = Number(grade[spec.key] ?? spec.def);
      input.disabled = disabled;
      input.value = String(val);
      setText(out, spec.format(val));
    }

    for (const group of RGB_GROUPS) {
      const triple = Array.isArray(grade[group.key]) ? grade[group.key] : [group.def, group.def, group.def];
      this._rgbResetButtons[group.key].disabled = disabled;
      for (const ch of CHANNELS) {
        const input = this._rgbInputs[group.key][ch.index];
        const out = this._rgbOutputs[group.key][ch.index];
        const val = Number(triple[ch.index] ?? group.def);
        input.disabled = disabled;
        input.value = String(val);
        setText(out, val.toFixed(2));
      }
    }

    this._syncLutOptions();
    this.clipLutSelect.disabled = disabled;
    this.clipLutIntensityInput.value = String(grade.lut_intensity ?? 1);
    setText(this.clipLutIntensityOutput, `${Math.round((grade.lut_intensity ?? 1) * 100)}%`);
    this.clipLutIntensityInput.disabled = disabled || !grade.lut_name;

    this.lookLutSelect.disabled = this._locked;
    const hasLookLut = Boolean(look?.lut_name);
    const lookBypassed = hasLookLut && look.enabled === false;
    const lookInt = look ? Number(look.lut_intensity ?? 1) : 1;
    this.lookBypassButton.disabled = this._locked || !hasLookLut;
    this.lookBypassButton.setAttribute('aria-pressed', String(lookBypassed));
    this.lookBypassBanner.hidden = !lookBypassed;
    this.lookLutIntensityInput.value = String(lookInt);
    setText(this.lookLutIntensityOutput, `${Math.round(lookInt * 100)}%`);
    this.lookLutIntensityInput.disabled = this._locked || !hasLookLut;

    this._syncLutButtons();
    this._syncBypassAndButtons(grade);
  }
}
