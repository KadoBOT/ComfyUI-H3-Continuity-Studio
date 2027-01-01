// Shared Prompt Presets & Visual Style Moodboards toolbar and popover controller.
// Mounted by TimelineEditor directly below the Clip prompt header (single clip) and
// optionally by BulkInspector (multi-clip apply) so creators can save and apply
// complete visual looks (text fields + style reference images + per-clip LoRAs).

import {setText} from './h3c_dom.mjs?v=59dbfd6fe908';
import {bindLabeledControl, bindTablist} from './h3c_a11y.mjs?v=07682f0adb7b';
import {createModalFocusManager} from './h3c_focus_trap.mjs?v=b350e23a78be';
import {formatUserError} from './h3c_copy.mjs?v=9c6375399648';
import {createAsyncResource, renderAsyncStatus, runAsyncAction} from './h3c_async.mjs?v=436057b1a295';
import {compilePromptSpec, createEmptyPromptSpec, normalizePromptSpec} from './h3c_prompt_spec.mjs?v=14ec68931b6a';
import {formatMissingLorasMessage} from './h3c_lora_controls.mjs?v=a14c7870aa13';
import * as tracks from './h3c_tracks.mjs?v=b260649e5924';
import {
  BUILTIN_PROMPT_PRESETS,
  PRESET_CATEGORIES,
  applyPresetLorasToBox,
  applyPresetToLegacyPrompt,
  applyPresetToSpec,
  applyPromptPresetMedia,
  deletePromptPreset,
  extractClipLorasFromClip,
  extractPresetFieldsFromClip,
  extractStyleImagesFromClip,
  fetchPromptPresets,
  filterPresets,
  findMissingPresetLoras,
  normalizePresetClipLoras,
  presetFieldBadges,
  promptPresetMediaUrl,
  remapPresetFieldsSlots,
  savePromptPreset,
} from './h3c_prompt_presets.mjs?v=c449987a8272';

const STYLE_ID = 'h3pf-presets-style';
let nextBarId = 0;

const el = (tag, cls, text) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
};

const button = (text, action) => {
  const node = el('button', 'h3ct-button', text);
  node.type = 'button';
  node.addEventListener('click', action);
  return node;
};

function shortLoraLabel(lora) {
  const raw = String(lora?.name ?? '').replaceAll('\\', '/');
  const base = raw.split('/').pop() || raw;
  const stem = base.replace(/\.(safetensors|pt|ckpt|bin)$/i, '');
  const sm = typeof lora?.strength_model === 'number' && Number.isFinite(lora.strength_model)
    ? lora.strength_model
    : 1.0;
  return sm === 1 ? stem : `${stem} (${sm})`;
}

function ensurePresetsStyle() {
  if (typeof document === 'undefined' || !document.head || document.getElementById(STYLE_ID)) return;
  const node = el('style');
  node.id = STYLE_ID;
  node.textContent = `
.h3pf-presets-bar{position:relative;display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin:0 0 8px;min-width:0}
.h3pf-presets-bar [hidden]{display:none!important}
.h3pf-presets-bar :is(input,select,button):focus-visible{outline:var(--h3c-focus-width,2px) solid var(--h3c-focus-color,#8fbcff);outline-offset:var(--h3c-focus-offset,1px)}
.h3pf-presets-bar input[type=checkbox]{width:auto}
.h3pf-presets-trigger{flex:1 1 130px;min-width:0;min-height:var(--h3c-target-min,24px);box-sizing:border-box;display:inline-flex;align-items:center;justify-content:space-between;gap:6px;padding:5px 9px;border:1px solid var(--h3c-border-control,#6b768c);border-radius:var(--h3c-control-radius,6px);background:var(--h3c-surface-low,#181c23);color:var(--h3c-text,#dfe3ea);font-size:12px;font-weight:500;cursor:pointer;text-align:left}
.h3pf-presets-trigger:hover{background:var(--h3c-surface-hover,#252a33);border-color:var(--h3c-state-active-border,#5b84c9)}
.h3pf-presets-trigger[aria-expanded=true]{border-color:var(--h3c-state-active-border,#5b84c9);background:var(--h3b-pressed,#2a3a55);color:var(--h3c-text-strong,#f0f3f8)}
.h3pf-presets-trigger-label{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.h3pf-presets-save-btn{flex:0 0 auto;min-height:var(--h3c-target-min,24px);box-sizing:border-box;white-space:nowrap}
.h3pf-presets-popover{position:absolute;left:0;right:0;top:calc(100% + 4px);z-index:40;display:flex;flex-direction:column;gap:8px;padding:10px;border:1px solid var(--h3c-border-control,#6b768c);border-radius:8px;background:var(--h3c-surface,#1d2027);color:var(--h3c-text,#dfe3ea);box-shadow:0 12px 28px rgba(0,0,0,.55)}
.h3pf-presets-search{width:100%;min-height:var(--h3c-target-min,24px);box-sizing:border-box;padding:6px 9px;border:1px solid var(--h3c-border-control,#6b768c);border-radius:var(--h3c-control-radius,6px);background:var(--h3c-surface-recessed,#12151b);color:var(--h3c-text,#dfe3ea);font-size:12px}
.h3pf-presets-search::placeholder{color:var(--h3c-placeholder,#9ca5b5)}
.h3pf-presets-search:focus{border-color:var(--h3c-state-active-border,#5b84c9)}
.h3pf-presets-tabs{display:flex;flex-wrap:wrap;align-items:center;gap:4px;padding-bottom:6px;border-bottom:1px solid var(--h3c-border-strong,#414754)}
.h3pf-presets-tab{min-height:var(--h3c-target-min,24px);box-sizing:border-box;padding:3px 9px;border:1px solid transparent;border-radius:5px;background:transparent;color:var(--h3c-text-muted,#9ca5b5);font-size:11px;font-weight:500;cursor:pointer}
.h3pf-presets-tab:hover{color:var(--h3c-text-strong,#f0f3f8);background:var(--h3c-surface-hover,#252a33)}
.h3pf-presets-tab[aria-selected=true]{background:var(--h3b-pressed,#2a3a55);border-color:var(--h3c-state-active-border,#5b84c9);color:var(--h3c-text-strong,#f0f3f8);font-weight:600}
.h3pf-presets-list{display:flex;flex-direction:column;gap:5px;max-height:260px;overflow-y:auto}
.h3pf-preset-row{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;padding:7px 8px;border:1px solid var(--h3c-border-control,#6b768c);border-radius:var(--h3c-control-radius,6px);background:var(--h3c-surface-low,#181c23)}
.h3pf-preset-row:hover{border-color:var(--h3c-state-active-border,#5b84c9)}
.h3pf-preset-info{min-width:0;flex:1 1 140px;display:flex;flex-direction:column;gap:4px}
.h3pf-preset-title{font-size:12px;font-weight:600;color:var(--h3c-text-strong,#f0f3f8);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.h3pf-preset-badge{display:inline-flex;align-items:center;align-self:flex-start;max-width:100%;padding:1px 6px;border-radius:4px;border:1px solid var(--h3c-border-control,#6b768c);background:var(--h3c-surface-recessed,#12151b);color:var(--h3c-text-muted,#9ca5b5);font-size:10px;font-weight:500;white-space:normal;overflow-wrap:anywhere}
.h3pf-preset-thumbs{display:flex;flex-wrap:wrap;align-items:center;gap:4px;margin-top:2px}
.h3pf-preset-thumb{width:34px;height:34px;object-fit:cover;border-radius:4px;border:1px solid var(--h3c-border-control,#6b768c);background:var(--h3c-surface-recessed,#12151b);display:block;flex:none}
.h3pf-preset-thumb-more{display:inline-flex;align-items:center;justify-content:center;min-width:26px;height:34px;padding:0 5px;border-radius:4px;border:1px solid var(--h3c-border-control,#6b768c);background:var(--h3c-surface-recessed,#12151b);color:var(--h3c-text-muted,#9ca5b5);font-size:10px;font-weight:600}
.h3pf-preset-loras{display:flex;flex-wrap:wrap;align-items:center;gap:4px;margin-top:1px}
.h3pf-preset-lora-pill{display:inline-flex;align-items:center;max-width:100%;padding:1px 6px;border-radius:999px;border:1px solid rgba(110,162,255,.4);background:rgba(61,107,184,.18);color:#cfe1ff;font-size:10px;font-weight:500;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.h3pf-preset-lora-pill.is-missing{border-color:rgba(240,196,122,.55);background:rgba(240,196,122,.14);color:#f6ddb0}
.h3pf-preset-actions{display:inline-flex;flex-wrap:wrap;align-items:center;gap:4px;flex:none}
.h3pf-preset-actions button,.h3pf-preset-save-actions button{min-height:var(--h3c-target-min,24px);box-sizing:border-box}
.h3pf-preset-empty{margin:4px 0;font-size:12px;color:var(--h3c-text-muted,#9ca5b5)}
.h3pf-preset-save-form{display:flex;flex-direction:column;gap:7px}
.h3pf-preset-save-form label{display:flex;flex-direction:column;gap:3px;font-size:11px;color:var(--h3c-text-muted,#9ca5b5)}
.h3pf-preset-save-form input[type=text],.h3pf-preset-save-form select{width:100%;min-height:var(--h3c-target-min,24px);box-sizing:border-box;padding:5px 8px;border:1px solid var(--h3c-border-control,#6b768c);border-radius:5px;background:var(--h3c-surface-recessed,#12151b);color:var(--h3c-text,#dfe3ea);font-size:12px}
.h3pf-preset-checks{display:flex;flex-wrap:wrap;gap:8px}
.h3pf-preset-checks label{flex-direction:row;align-items:center;gap:4px;font-size:11px;color:var(--h3c-text,#dfe3ea);cursor:pointer}
.h3pf-preset-media-section{display:flex;flex-direction:column;gap:5px;padding-top:4px;border-top:1px solid var(--h3c-border-strong,#414754)}
.h3pf-preset-media-heading{font-size:11px;font-weight:600;color:var(--h3c-text-muted,#9ca5b5)}
.h3pf-preset-media-grid{display:flex;flex-wrap:wrap;gap:6px;max-height:110px;overflow-y:auto}
.h3pf-preset-media-item{display:inline-flex;flex-direction:row!important;align-items:center;gap:5px;padding:3px 6px;border:1px solid var(--h3c-border-control,#6b768c);border-radius:5px;background:var(--h3c-surface-recessed,#12151b);color:var(--h3c-text,#dfe3ea)!important;font-size:11px;cursor:pointer;max-width:100%}
.h3pf-preset-media-thumb{width:24px;height:24px;object-fit:cover;border-radius:3px;border:1px solid var(--h3c-border-control,#6b768c);flex:none}
.h3pf-preset-media-name{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:110px}
.h3pf-preset-lora-section{display:flex;flex-direction:column;gap:4px;padding-top:4px;border-top:1px solid var(--h3c-border-strong,#414754)}
.h3pf-preset-lora-check{flex-direction:row!important;align-items:center;gap:5px;font-size:11px;color:var(--h3c-text,#dfe3ea)!important;cursor:pointer}
.h3pf-preset-save-actions{display:flex;flex-wrap:wrap;align-items:center;justify-content:flex-end;gap:6px;margin-top:2px}
.h3pf-preset-status{margin:0;font-size:11px;color:#f3b0a8}
.h3pf-preset-warning{flex:1 1 100%;margin:2px 0 0;padding:6px 8px;border-radius:5px;border:1px solid rgba(240,196,122,.45);background:rgba(240,196,122,.12);color:#f6ddb0;font-size:11px;line-height:1.35}
@media (pointer: coarse){
  .h3pf-presets-trigger,.h3pf-presets-save-btn,.h3pf-presets-search,.h3pf-presets-tab,.h3pf-preset-actions button,.h3pf-preset-save-actions button,.h3pf-preset-save-form input[type=text],.h3pf-preset-save-form select{min-height:var(--h3c-target-coarse,44px)}
  .h3pf-presets-tab,.h3pf-preset-actions button,.h3pf-preset-save-actions button{min-width:var(--h3c-target-coarse,44px)}
}
@media (forced-colors: active){
  .h3pf-presets-popover{border-color:CanvasText;background:Canvas;color:CanvasText}
  .h3pf-presets-trigger,.h3pf-presets-search,.h3pf-preset-row,.h3pf-preset-badge,.h3pf-preset-thumb,.h3pf-preset-lora-pill,.h3pf-preset-save-form input[type=text],.h3pf-preset-save-form select{border-color:ButtonBorder}
  .h3pf-presets-tab[aria-selected=true]{border-color:Highlight;background:Highlight;color:HighlightText;forced-color-adjust:none}
  .h3pf-presets-bar :is(input,select,button):focus-visible{outline:2px solid Highlight;outline-offset:2px}
}
`;
  document.head.append(node);
}

export class PromptPresetsBar {
  constructor(editor, {bulk = false} = {}) {
    ensurePresetsStyle();
    this.editor = editor;
    this._bulk = Boolean(bulk);
    this._uid = ++nextBarId;
    this._presets = BUILTIN_PROMPT_PRESETS.map(p => ({
      ...p,
      fields: {...p.fields},
      style_images: [],
      clip_loras: [],
    }));
    this._loaded = false;
    this._loading = false;
    this._open = false;
    this._mode = 'browse';
    this._scope = 'all';
    this._query = '';
    this._error = '';
    this._errorKind = null;
    this._warning = '';
    this._lastPresetTitle = '';
    this._listSig = '';
    this._videoId = undefined;
    this._destroyed = false;
    this._mutationSeq = 0;
    this._saveSession = 0;
    this._saving = false;
    this._applying = false;
    this._deletingIds = new Set();
    this._saveImageChecks = new Map();
    this._saveClipLoras = [];
    this._presetsResource = createAsyncResource({
      isAvailable: () => Boolean(this._presetFetch()),
      fallbackError: 'Could not load workspace presets.',
      load: async () => fetchPromptPresets(this._presetFetch()),
    });
    this._opener = null;
    this._outsideHandler = null;
    this._escapeHandler = null;
    this._escapeTarget = null;
    this._scopeTablist = null;
    this._focusManager = createModalFocusManager({
      container: () => this.els?.popover,
      fallbackFocus: () => (this._opener && this._opener.isConnected !== false && !this._opener.disabled ? this._opener : this.els?.trigger),
    });
    this.els = this._build();
    this.root = this.els.root;
  }

  _tags() {
    if (typeof this.editor?.tags === 'function') return this.editor.tags() ?? [];
    return this.editor?.pickedInfo?.().tags ?? [];
  }

  _presetFetch() {
    return this.editor?.host?.promptPresetFetch ?? null;
  }

  _isReadOnly() {
    return Boolean(this.editor?.readOnly?.length);
  }

  _hasSpec(video) {
    return Boolean(video?.prompt_spec && typeof video.prompt_spec === 'object');
  }

  _selectedBoxes() {
    const boxes = Array.isArray(this.editor?.state?.boxes) ? this.editor.state.boxes : [];
    const sel = this.editor?.selectedIds;
    if (sel instanceof Set && sel.size > 0) {
      return boxes.filter(b => sel.has(b.id));
    }
    const cur = this.editor?.box?.() ?? this.editor?.video?.();
    return cur ? [cur] : [];
  }

  _activeBox() {
    return this.editor?.box?.() ?? this.editor?.video?.() ?? null;
  }

  _build() {
    const prefix = `h3pf-presets-${this._uid}`;
    const popoverId = `${prefix}-popover`;

    const root = el('div', 'h3pf-presets-bar');
    const trigger = el('button', 'h3pf-presets-trigger');
    trigger.type = 'button';
    trigger.setAttribute('aria-haspopup', 'dialog');
    trigger.setAttribute('aria-expanded', 'false');
    trigger.setAttribute('aria-controls', popoverId);
    const triggerLabel = el('span', 'h3pf-presets-trigger-label', this._bulk ? 'Apply Moodboard' : 'Presets');
    const triggerChevron = el('span', 'h3pf-presets-chevron', '▾');
    triggerChevron.setAttribute('aria-hidden', 'true');
    trigger.append(triggerLabel, triggerChevron);
    trigger.addEventListener('click', () => {
      if (this._open && this._mode === 'browse') {
        this.close({restoreFocus: true});
      } else {
        this.open('browse');
      }
    });

    const saveBtn = button('Save Look from Clip', () => {
      if (this._isReadOnly() || this._bulk) return;
      if (this._open && this._mode === 'save') {
        this.close({restoreFocus: true});
      } else {
        this.open('save');
      }
    });
    saveBtn.classList.add('h3pf-presets-save-btn');
    saveBtn.setAttribute('aria-haspopup', 'dialog');
    saveBtn.setAttribute('aria-expanded', 'false');
    saveBtn.setAttribute('aria-controls', popoverId);
    saveBtn.title = 'Save active style, lighting, framing, camera, reference images, and clip LoRAs as a reusable workspace moodboard';
    if (this._bulk) saveBtn.hidden = true;

    const popover = el('div', 'h3pf-presets-popover');
    popover.id = popoverId;
    popover.setAttribute('role', 'dialog');
    popover.setAttribute('aria-modal', 'true');
    popover.setAttribute('aria-label', 'Prompt presets and visual moodboards');
    popover.hidden = true;
    root.addEventListener('keydown', (event) => {
      if (this._open && event.key === 'Escape') {
        event.preventDefault?.();
        event.stopPropagation?.();
        this.close({restoreFocus: true});
      }
    });

    const browseWrap = el('div', 'h3pf-presets-browse');
    const searchInput = el('input', 'h3pf-presets-search');
    searchInput.type = 'text';
    searchInput.placeholder = 'Search presets, moodboards, LoRAs...';
    searchInput.setAttribute('aria-label', 'Search presets');
    searchInput.addEventListener('input', () => {
      this._query = searchInput.value;
      this._renderList();
    });

    const scopeTabs = el('div', 'h3pf-presets-tabs');
    const scopeBtns = new Map();
    const tabEntries = [];
    for (const [scopeKey, scopeLabel] of [['all', 'All'], ['workspace', 'Workspace'], ['builtin', 'Built-in']]) {
      const tabBtn = el('button', 'h3pf-presets-tab', scopeLabel);
      tabBtn.type = 'button';
      tabBtn.dataset.scope = scopeKey;
      tabBtn.addEventListener('click', () => {
        this._scope = scopeKey;
        this._renderPopover();
      });
      scopeBtns.set(scopeKey, tabBtn);
      tabEntries.push({key: scopeKey, tab: tabBtn});
      scopeTabs.append(tabBtn);
    }

    const listEl = el('div', 'h3pf-presets-list');
    this._scopeTablist = bindTablist({
      container: scopeTabs,
      tabs: tabEntries,
      panel: listEl,
      activeKey: this._scope,
      prefix: `${prefix}-scope`,
      label: 'Preset scope',
      onSelect: (nextScope) => {
        this._scope = nextScope;
        this._renderPopover();
      },
    });
    browseWrap.append(searchInput, scopeTabs, listEl);

    const saveForm = el('div', 'h3pf-preset-save-form');
    saveForm.hidden = true;
    const titleLabel = el('label', null, 'Moodboard / preset name');
    const titleInput = el('input');
    titleInput.type = 'text';
    titleInput.placeholder = 'e.g. Warm Golden Hour';
    titleInput.setAttribute('aria-label', 'Moodboard / preset name');
    titleLabel.append(titleInput);

    const catLabel = el('label', null, 'Category');
    const catSelect = el('select');
    catSelect.setAttribute('aria-label', 'Preset category');
    for (const cat of PRESET_CATEGORIES) {
      const opt = el('option', null, cat.label);
      opt.value = cat.value;
      catSelect.append(opt);
    }
    catLabel.append(catSelect);

    const descLabel = el('label', null, 'Description (optional)');
    const descInput = el('input');
    descInput.type = 'text';
    descInput.placeholder = 'Short note about this visual look';
    descLabel.append(descInput);
    bindLabeledControl({
      label: descLabel,
      control: descInput,
      description: 'Preset description',
    });

    const checksWrap = el('div', 'h3pf-preset-checks');
    const groupChecks = new Map();
    for (const [gKey, gLabel] of [['style', 'Style'], ['lighting', 'Lighting'], ['camera_chain', 'Camera'], ['composition', 'Framing']]) {
      const lbl = el('label');
      const chk = el('input');
      chk.type = 'checkbox';
      chk.checked = true;
      lbl.append(chk, el('span', null, gLabel));
      groupChecks.set(gKey, chk);
      checksWrap.append(lbl);
    }

    const mediaSection = el('div', 'h3pf-preset-media-section');
    mediaSection.hidden = true;
    const mediaHeading = el('div', 'h3pf-preset-media-heading', 'Style reference images');
    const mediaGrid = el('div', 'h3pf-preset-media-grid');
    mediaSection.append(mediaHeading, mediaGrid);

    const loraSection = el('div', 'h3pf-preset-lora-section');
    loraSection.hidden = true;
    const loraCheckLabel = el('label', 'h3pf-preset-lora-check');
    const loraCheck = el('input');
    loraCheck.type = 'checkbox';
    loraCheck.checked = true;
    const loraCheckText = el('span', null, 'Include clip LoRAs');
    loraCheckLabel.append(loraCheck, loraCheckText);
    loraSection.append(loraCheckLabel);

    const saveStatus = el('p', 'h3pf-preset-status', '');
    saveStatus.setAttribute('role', 'status');
    saveStatus.hidden = true;

    const saveActions = el('div', 'h3pf-preset-save-actions');
    const cancelSaveBtn = button('Cancel', () => this.close({restoreFocus: true}));
    const confirmSaveBtn = button('Save moodboard', () => this.savePreset());
    confirmSaveBtn.classList.add('h3ct-primary');
    saveActions.append(cancelSaveBtn, confirmSaveBtn);
    saveForm.append(titleLabel, catLabel, descLabel, checksWrap, mediaSection, loraSection, saveStatus, saveActions);

    const statusEl = el('p', 'h3pf-preset-status', '');
    statusEl.hidden = true;

    const warningEl = el('p', 'h3pf-preset-warning', '');
    warningEl.setAttribute('role', 'status');
    warningEl.setAttribute('aria-live', 'polite');
    warningEl.hidden = true;

    popover.append(browseWrap, saveForm, statusEl);
    root.append(trigger, saveBtn, popover, warningEl);
    return {
      root, trigger, triggerLabel, saveBtn, popover, browseWrap, searchInput, scopeTabs, scopeBtns, listEl,
      saveForm, titleInput, catSelect, descInput, groupChecks, mediaSection, mediaGrid,
      loraSection, loraCheck, loraCheckText, saveStatus, confirmSaveBtn, cancelSaveBtn, statusEl, warningEl,
    };
  }

  _bindDocumentListeners() {
    if (!this._outsideHandler && typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
      this._outsideHandler = (event) => {
        if (!this._open) return;
        if (typeof this.root.contains === 'function' && this.root.contains(event?.target)) return;
        this.close();
      };
      document.addEventListener('pointerdown', this._outsideHandler, true);
    }
    const keyTarget = typeof globalThis.window?.addEventListener === 'function'
      ? globalThis.window
      : (typeof document !== 'undefined' && typeof document.addEventListener === 'function' ? document : null);
    if (!this._escapeHandler && keyTarget) {
      this._escapeHandler = (event) => {
        if (!this._open || event?.key !== 'Escape') return;
        event.preventDefault?.();
        event.stopPropagation?.();
        this.close({restoreFocus: true});
      };
      this._escapeTarget = keyTarget;
      keyTarget.addEventListener('keydown', this._escapeHandler, true);
    }
  }

  _unbindDocumentListeners() {
    if (this._outsideHandler && typeof document !== 'undefined' && typeof document.removeEventListener === 'function') {
      document.removeEventListener('pointerdown', this._outsideHandler, true);
    }
    if (this._escapeHandler && typeof this._escapeTarget?.removeEventListener === 'function') {
      this._escapeTarget.removeEventListener('keydown', this._escapeHandler, true);
    }
    this._outsideHandler = null;
    this._escapeHandler = null;
    this._escapeTarget = null;
  }

  async refresh({force = false} = {}) {
    if (this._destroyed) return;
    if (!force && this._loading) return;
    if (this._loaded && !force) return;
    const fetchImpl = this._presetFetch();
    if (!fetchImpl) {
      this._presetsResource.reset();
      this._loaded = true;
      this._loading = false;
      this._error = '';
      this._errorKind = null;
      this._renderPopover();
      return;
    }
    const mutSeqAtStart = this._mutationSeq;
    this._loading = true;
    this._error = '';
    this._errorKind = null;
    this._renderPopover();
    const pending = this._presetsResource.load(undefined, {force: true});
    const reqGen = this._presetsResource.generation;
    try {
      const data = await pending;
      if (this._destroyed || !this._presetsResource.isCurrent(reqGen) || this._mutationSeq !== mutSeqAtStart) return;
      if (this._presetsResource.status === 'error') {
        this._error = this._presetsResource.errorMessage || 'Could not load workspace presets.';
        this._errorKind = 'load';
      } else {
        if (Array.isArray(data?.presets)) {
          this._presets = data.presets;
        }
        this._loaded = true;
        this._error = '';
        this._errorKind = null;
      }
    } finally {
      if (this._presetsResource.isCurrent(reqGen)) {
        this._loading = false;
        if (!this._destroyed) this._renderPopover();
      }
    }
  }

  _populateSaveMoodboardOptions(video) {
    const bar = this.els;
    const pictures = Array.isArray(this.editor?.state?.pictures) ? this.editor.state.pictures : [];
    const {matched, available} = extractStyleImagesFromClip(video, pictures);
    const matchedSlots = new Set(matched.map(p => p.slot));

    this._saveImageChecks.clear();
    bar.mediaGrid.replaceChildren();
    if (available.length) {
      bar.mediaSection.hidden = false;
      for (const pic of available) {
        const lbl = el('label', 'h3pf-preset-media-item');
        const chk = el('input');
        chk.type = 'checkbox';
        chk.checked = matchedSlots.has(pic.slot);
        lbl.append(chk);
        const viewUrl = typeof this.editor?.host?.viewUrl === 'function' ? this.editor.host.viewUrl(pic.file) : '';
        if (viewUrl) {
          const thumb = el('img', 'h3pf-preset-media-thumb');
          thumb.src = viewUrl;
          thumb.alt = pic.title;
          thumb.loading = 'lazy';
          lbl.append(thumb);
        }
        const nameSpan = el('span', 'h3pf-preset-media-name', `@${pic.slot} ${pic.title}`);
        nameSpan.title = `${pic.slot}: ${pic.title}`;
        lbl.append(nameSpan);
        this._saveImageChecks.set(pic.slot, {chk, pic});
        bar.mediaGrid.append(lbl);
      }
    } else {
      bar.mediaSection.hidden = true;
    }

    const activeBox = this._activeBox();
    const loras = extractClipLorasFromClip(activeBox);
    this._saveClipLoras = loras;
    if (loras.length) {
      bar.loraSection.hidden = false;
      bar.loraCheck.checked = true;
      const preview = loras.slice(0, 3).map(shortLoraLabel).join(', ');
      const extra = loras.length > 3 ? ` +${loras.length - 3} more` : '';
      setText(bar.loraCheckText, `Include clip LoRAs (${loras.length}): ${preview}${extra}`);
    } else {
      bar.loraSection.hidden = true;
      bar.loraCheck.checked = false;
    }
  }

  open(mode = 'browse') {
    if (this._destroyed) return;
    if (mode === 'save' && (this._isReadOnly() || this._bulk)) return;
    if (this._focusManager.isActive()) {
      this._focusManager.deactivate({restoreFocus: false});
    }
    this._opener = mode === 'save' ? this.els.saveBtn : this.els.trigger;
    this._open = true;
    this._mode = mode;
    this._error = '';
    this._errorKind = null;
    this._saveSession++;
    this._bindDocumentListeners();
    if (mode === 'save') {
      const video = this.editor?.video?.();
      const extracted = extractPresetFieldsFromClip(video, {shotIndex: 0, tags: this._tags()});
      const bar = this.els;
      bar.titleInput.value = '';
      bar.descInput.value = '';
      bar.catSelect.value = 'look';
      const hasAny = Object.keys(extracted).length > 0;
      for (const [gKey, chk] of bar.groupChecks.entries()) {
        chk.checked = hasAny ? Boolean(extracted[gKey]) : true;
      }
      this._populateSaveMoodboardOptions(video);
      bar.saveStatus.setAttribute('role', 'status');
      setText(bar.saveStatus, '');
      bar.saveStatus.hidden = true;
    }
    this.refresh({force: mode === 'browse'});
    this._renderPopover();
    this._focusManager.activate({
      previousFocus: null,
      initialFocus: mode === 'save' ? this.els.titleInput : this.els.searchInput,
    });
  }

  close({restoreFocus = false} = {}) {
    const wasOpen = this._open;
    this._open = false;
    this._error = '';
    this._errorKind = null;
    this._saveSession++;
    this._unbindDocumentListeners();
    if (!this._destroyed) this._renderPopover();
    this._focusManager.deactivate({restoreFocus: Boolean(restoreFocus && wasOpen && !this._destroyed)});
  }

  _setWarning(message) {
    this._warning = String(message ?? '').trim();
    if (this.els?.warningEl) {
      setText(this.els.warningEl, this._warning);
      this.els.warningEl.hidden = !this._warning;
    }
  }

  render() {
    if (this._destroyed) return;
    if (this._bulk) {
      const selCount = this._selectedBoxes().length;
      if (selCount < 2) {
        this.root.hidden = true;
        if (this._open || this._outsideHandler || this._escapeHandler) this.close();
        return;
      }
      this.root.hidden = false;
      this._renderPopover();
      return;
    }
    const video = this.editor?.video?.();
    if (!video) {
      this.root.hidden = true;
      if (this._open || this._outsideHandler || this._escapeHandler) this.close();
      return;
    }
    this.root.hidden = false;
    if (this._videoId !== undefined && this._videoId !== video.id) {
      this._lastPresetTitle = '';
      this._setWarning('');
      this._saveSession++;
      if (this._open) this.close();
    }
    this._videoId = video.id;
    this._renderPopover();
  }

  _targetLockState(targetBoxes = null) {
    const state = this.editor?.state;
    const candidates = Array.isArray(targetBoxes)
      ? targetBoxes.filter(Boolean)
      : (this._bulk
        ? this._selectedBoxes()
        : [this._activeBox() || this.editor?.video?.()].filter(Boolean));
    const lockedBoxes = [];
    const unlockedBoxes = [];
    const trackIds = new Set();
    const trackNames = new Set();
    for (const box of candidates) {
      if (state && tracks.isBoxOnLockedTrack(state, box)) {
        lockedBoxes.push(box);
        const track = tracks.trackForBox(state, box);
        if (track?.id) trackIds.add(track.id);
        trackNames.add(track?.name || box.track || 'Locked track');
      } else {
        unlockedBoxes.push(box);
      }
    }
    const lockedTrackIds = [...trackIds];
    const lockedTrackNames = [...trackNames];
    const allLocked = lockedBoxes.length > 0 && unlockedBoxes.length === 0;
    const message = lockedTrackIds.length === 1
      ? tracks.trackLockedMessage(state, lockedTrackIds[0])
      : (lockedBoxes.length > 0 ? `Tracks (${lockedTrackNames.join(', ')}) are locked. Unlock them to edit.` : '');
    const skippedMessage = lockedBoxes.length > 0 && unlockedBoxes.length > 0
      ? `Skipped ${lockedBoxes.length} clip${lockedBoxes.length === 1 ? '' : 's'} on ${lockedTrackNames.length === 1 ? `locked track (${lockedTrackNames[0]})` : `locked tracks (${lockedTrackNames.join(', ')})`}.`
      : '';
    return {
      lockedBoxes,
      unlockedBoxes,
      allLocked,
      hasLocked: lockedBoxes.length > 0,
      lockedTrackIds,
      lockedTrackNames,
      message,
      skippedMessage,
    };
  }

  _renderPopover() {
    if (this._destroyed) return;
    const bar = this.els;
    const readOnly = this._isReadOnly();
    const lockState = this._targetLockState();
    if ((readOnly || this._bulk) && this._mode === 'save') {
      this._mode = 'browse';
      this._saveSession++;
    }
    const isSave = this._open && this._mode === 'save' && !readOnly && !this._bulk;
    const isBrowse = this._open && !isSave;
    const selCount = this._bulk ? lockState.unlockedBoxes.length : 1;
    const defaultLabel = this._bulk
      ? (lockState.allLocked ? 'Moodboard (Locked)' : `Apply Moodboard (${selCount} clips)`)
      : (lockState.allLocked ? 'Presets (Locked)' : 'Presets');
    setText(bar.triggerLabel, this._lastPresetTitle && !lockState.allLocked ? `${this._bulk ? 'Moodboard' : 'Presets'}: ${this._lastPresetTitle}` : defaultLabel);
    bar.trigger.disabled = lockState.allLocked;
    if (lockState.allLocked) {
      bar.trigger.title = lockState.message;
      bar.trigger.dataset.trackLocked = '1';
    } else {
      bar.trigger.title = this._bulk
        ? 'Apply a saved visual moodboard or prompt preset to selected clips'
        : 'Browse and apply prompt presets or visual moodboards';
      delete bar.trigger.dataset.trackLocked;
    }
    bar.trigger.setAttribute('aria-expanded', String(isBrowse));
    bar.saveBtn.setAttribute('aria-expanded', String(isSave));
    bar.saveBtn.disabled = readOnly;
    bar.popover.hidden = !this._open;
    setText(bar.warningEl, this._warning);
    bar.warningEl.hidden = !this._warning;
    if (!this._open) return;

    bar.browseWrap.hidden = isSave;
    bar.saveForm.hidden = !isSave;
    bar.confirmSaveBtn.disabled = readOnly || this._saving;
    if (!isSave && this._loading) {
      renderAsyncStatus(bar.statusEl, {message: 'Loading presets…', showRetry: false});
    } else if (!isSave && this._error) {
      const isLoadError = this._errorKind === 'load' && this._presetsResource.status === 'error';
      renderAsyncStatus(bar.statusEl, {
        message: this._error,
        showRetry: isLoadError,
        role: this._errorKind === 'delete' || this._errorKind === 'apply' ? 'alert' : 'status',
        onRetry: isLoadError ? () => this.refresh({force: true}) : null,
      });
    } else {
      renderAsyncStatus(bar.statusEl, {message: ''});
    }

    this._scopeTablist?.sync?.(this._scope);
    if (!isSave) this._renderList();
  }

  _renderList() {
    const bar = this.els;
    const readOnly = this._isReadOnly();
    const lockState = this._targetLockState();
    const selCount = this._bulk ? lockState.unlockedBoxes.length : 1;
    const installedLoras = Array.isArray(this.editor?.loraChoices) ? this.editor.loraChoices : null;
    const items = filterPresets(this._presets, {q: this._query, scope: this._scope});
    const sig = JSON.stringify([
      readOnly,
      lockState.allLocked,
      lockState.lockedBoxes.length,
      Boolean(this._loading),
      Boolean(this._applying),
      selCount,
      installedLoras ? installedLoras.length : -1,
      items.map(p => [
        p.id, p.title, p.description ?? '', Boolean(p.builtin), p.updated ?? 0,
        p.fields ?? null, p.style_images ?? [], p.clip_loras ?? [],
        presetFieldBadges(p.fields, p), this._deletingIds.has(p.id),
      ]),
    ]);
    if (sig === this._listSig && (bar.listEl.childNodes?.length ?? 0) > 0) return;
    this._listSig = sig;
    bar.listEl.replaceChildren();
    if (this._loading && !items.length) {
      const loadingEl = el('p', 'h3pf-preset-empty h3pf-preset-loading', 'Loading presets…');
      loadingEl.setAttribute('aria-hidden', 'true');
      bar.listEl.append(loadingEl);
      return;
    }
    if (!items.length) {
      bar.listEl.append(el('p', 'h3pf-preset-empty', 'No matching presets.'));
      return;
    }
    for (const preset of items) {
      const row = el('div', 'h3pf-preset-row');
      row.dataset.presetId = preset.id;
      const info = el('div', 'h3pf-preset-info');
      const titleEl = el('span', 'h3pf-preset-title', preset.title);
      if (preset.description) titleEl.title = preset.description;
      const badgeEl = el('span', 'h3pf-preset-badge', presetFieldBadges(preset.fields, preset));
      info.append(titleEl, badgeEl);

      const styleImages = Array.isArray(preset.style_images) ? preset.style_images : [];
      if (styleImages.length) {
        const thumbsEl = el('div', 'h3pf-preset-thumbs');
        const visible = styleImages.slice(0, 4);
        for (const img of visible) {
          const src = img?.media_url || promptPresetMediaUrl(preset.id, img?.filename);
          if (!src) continue;
          const imgEl = el('img', 'h3pf-preset-thumb');
          imgEl.src = src;
          imgEl.alt = img?.title || img?.original_filename || 'Style reference';
          imgEl.title = imgEl.alt;
          imgEl.loading = 'lazy';
          thumbsEl.append(imgEl);
        }
        if (styleImages.length > 4) {
          thumbsEl.append(el('span', 'h3pf-preset-thumb-more', `+${styleImages.length - 4}`));
        }
        if (thumbsEl.childNodes.length) info.append(thumbsEl);
      }

      const clipLoras = Array.isArray(preset.clip_loras) ? preset.clip_loras : [];
      if (clipLoras.length) {
        const missingSet = new Set(installedLoras ? findMissingPresetLoras(clipLoras, installedLoras) : []);
        const lorasEl = el('div', 'h3pf-preset-loras');
        for (const lora of clipLoras.slice(0, 3)) {
          const isMissing = missingSet.has(lora.name);
          const pill = el(
            'span',
            isMissing ? 'h3pf-preset-lora-pill is-missing' : 'h3pf-preset-lora-pill',
            `LoRA: ${shortLoraLabel(lora)}${isMissing ? ' (missing)' : ''}`,
          );
          pill.title = isMissing
            ? `${lora.name} (not found in models/loras)`
            : `${lora.name} (model ${lora.strength_model ?? 1})`;
          lorasEl.append(pill);
        }
        if (clipLoras.length > 3) {
          lorasEl.append(el('span', 'h3pf-preset-lora-pill', `+${clipLoras.length - 3} more`));
        }
        info.append(lorasEl);
      }

      const presetId = preset.id;
      const presetName = String(preset.title ?? '').trim() || 'preset';
      const livePreset = () => this._presets.find(p => p.id === presetId) || preset;
      const actions = el('div', 'h3pf-preset-actions');
      const applyLabel = this._bulk ? `Apply to ${selCount}` : 'Apply';
      const applyBtn = button(applyLabel, (event) => {
        const viaKeyboard = !(Number(event?.detail) > 0);
        this.applyPreset(livePreset(), {restoreFocus: viaKeyboard});
      });
      applyBtn.disabled = readOnly || lockState.allLocked || this._applying;
      applyBtn.setAttribute('aria-label', `Apply ${presetName}`);
      applyBtn.title = readOnly
        ? 'Timeline is read-only'
        : lockState.allLocked
          ? lockState.message
          : (this._bulk
            ? `Apply "${preset.title}" moodboard to ${selCount} selected clips`
            : `Apply "${preset.title}" look fields to this clip`);
      actions.append(applyBtn);

      if (!preset.builtin && !this._bulk) {
        const deleting = this._deletingIds.has(preset.id);
        const delBtn = button(deleting ? 'Deleting…' : 'Delete', (event) => {
          const viaKeyboard = !(Number(event?.detail) > 0);
          this.deletePreset(livePreset(), {viaKeyboard, buttonEl: delBtn});
        });
        delBtn.disabled = readOnly || deleting;
        if (deleting) delBtn.setAttribute('aria-busy', 'true');
        delBtn.setAttribute('aria-label', `${deleting ? 'Deleting…' : 'Delete'} ${presetName}`);
        delBtn.title = readOnly ? 'Timeline is read-only' : `Delete workspace preset "${preset.title}"`;
        actions.append(delBtn);
      }
      row.append(info, actions);
      bar.listEl.append(row);
    }
  }

  _applyFieldsAndLorasToTargets(effectivePreset, {
    shotIndex = 0,
    targetBoxes = null,
    importedPictures = null,
    serverMissingLoras = null,
  } = {}) {
    const fields = effectivePreset?.fields && typeof effectivePreset.fields === 'object' ? effectivePreset.fields : {};
    const hasFields = Object.keys(fields).length > 0;
    const clipLoras = normalizePresetClipLoras(effectivePreset?.clip_loras);
    const hasLoras = clipLoras.length > 0;
    const hasPictures = Array.isArray(importedPictures);
    const installedLoras = Array.isArray(this.editor?.loraChoices) ? this.editor.loraChoices : null;

    const boxesToUpdate = Array.isArray(targetBoxes)
      ? targetBoxes.filter(Boolean)
      : (this._bulk ? this._selectedBoxes() : null);

    // Multi-clip apply path (BulkInspector or explicit targetBoxes)
    if (boxesToUpdate) {
      if (!boxesToUpdate.length) return false;
      const lockState = this._targetLockState(boxesToUpdate);
      if (lockState.allLocked) {
        this._setWarning(lockState.message);
        this.editor?.notifyTrackLocked?.(lockState.message);
        this.editor?.bulkInspector?.setNotice?.(lockState.message, true);
        return false;
      }
      const unlockedTargets = lockState.unlockedBoxes;
      if (!unlockedTargets.length) return false;
      this.editor.host?.undoStep?.();
      if (hasPictures && this.editor?.state) {
        this.editor.state.pictures = importedPictures;
      }
      for (const box of unlockedTargets) {
        if (hasFields) {
          const useSpec = this._hasSpec(box) || (!this.editor?.rawPrompt && !String(box.prompt ?? '').trim());
          if (useSpec) {
            const baseSpec = this._hasSpec(box)
              ? normalizePromptSpec(box.prompt_spec)
              : createEmptyPromptSpec({advanced: this.editor?.promptForm?.advancedPins?.get?.(box.id) === true});
            const nextSpec = normalizePromptSpec(applyPresetToSpec(baseSpec, effectivePreset, {shotIndex}));
            box.prompt_spec = nextSpec;
            box.prompt = compilePromptSpec(nextSpec);
          } else {
            box.prompt = applyPresetToLegacyPrompt(String(box.prompt ?? ''), effectivePreset, {
              shot: shotIndex + 1,
              tags: this._tags(),
            });
          }
        }
        if (hasLoras) {
          applyPresetLorasToBox(box, clipLoras, {installedLoras});
        }
      }
      this.editor.commit?.();
      this.editor.host?.undoStep?.();
      this.editor.pictures?.render?.();
      const missing = Array.isArray(serverMissingLoras) && serverMissingLoras.length
        ? serverMissingLoras
        : (installedLoras ? findMissingPresetLoras(clipLoras, installedLoras) : []);
      const warnings = [formatMissingLorasMessage(missing), lockState.skippedMessage].filter(Boolean);
      const warningText = warnings.join(' ');
      this._setWarning(warningText);
      if (lockState.skippedMessage) {
        this.editor?.bulkInspector?.setNotice?.(warningText, true);
        this.editor?.host?.showStatusToast?.(lockState.skippedMessage, {error: true});
      }
      return true;
    }

    // Single-clip apply path
    const video = this.editor?.video?.();
    const activeBox = this._activeBox();
    if (!video) return false;
    const singleLock = this._targetLockState([activeBox || video]);
    if (singleLock.allLocked) {
      this._setWarning(singleLock.message);
      this.editor?.notifyTrackLocked?.(singleLock.message);
      return false;
    }

    const needsDirectCommit = hasPictures || hasLoras;
    let ok = false;

    if (!needsDirectCommit) {
      // Pure text-only preset: use existing editor.applyPromptSpec / applyPrompt hooks directly.
      const useSpec = this._hasSpec(video) || (!this.editor?.rawPrompt && !String(video.prompt ?? '').trim());
      if (useSpec) {
        const baseSpec = this._hasSpec(video)
          ? normalizePromptSpec(video.prompt_spec)
          : createEmptyPromptSpec({advanced: this.editor?.promptForm?.advancedPins?.get?.(video.id) === true});
        const nextSpec = applyPresetToSpec(baseSpec, effectivePreset, {shotIndex});
        if (typeof this.editor.applyPromptSpec === 'function') {
          ok = this.editor.applyPromptSpec(nextSpec, {structural: true}) !== false;
        } else {
          const norm = normalizePromptSpec(nextSpec);
          video.prompt_spec = norm;
          video.prompt = compilePromptSpec(norm);
          this.editor.host?.undoStep?.();
          this.editor.commit?.();
          this.editor.host?.undoStep?.();
          ok = true;
        }
      } else {
        const source = String(video.prompt ?? '');
        const nextText = applyPresetToLegacyPrompt(source, effectivePreset, {shot: shotIndex + 1, tags: this._tags()});
        if (typeof this.editor.applyPrompt === 'function') {
          ok = this.editor.applyPrompt(source, nextText, {structural: true}) !== false;
        } else {
          video.prompt = nextText;
          if (this.editor.promptEl) this.editor.promptEl.value = nextText;
          this.editor.host?.undoStep?.();
          this.editor.commit?.();
          this.editor.host?.undoStep?.();
          ok = true;
        }
      }
      if (ok) this._setWarning('');
      return ok;
    }

    // Combined moodboard apply (pictures and/or LoRAs + optional text fields) as a single undo step.
    this.editor.host?.undoStep?.();
    if (hasPictures && this.editor?.state) {
      this.editor.state.pictures = importedPictures;
    }
    if (hasFields) {
      const useSpec = this._hasSpec(video) || (!this.editor?.rawPrompt && !String(video.prompt ?? '').trim());
      if (useSpec) {
        const baseSpec = this._hasSpec(video)
          ? normalizePromptSpec(video.prompt_spec)
          : createEmptyPromptSpec({advanced: this.editor?.promptForm?.advancedPins?.get?.(video.id) === true});
        const norm = normalizePromptSpec(applyPresetToSpec(baseSpec, effectivePreset, {shotIndex}));
        video.prompt_spec = norm;
        video.prompt = compilePromptSpec(norm);
      } else {
        const nextText = applyPresetToLegacyPrompt(String(video.prompt ?? ''), effectivePreset, {
          shot: shotIndex + 1,
          tags: this._tags(),
        });
        video.prompt = nextText;
        if (this.editor.promptEl) this.editor.promptEl.value = nextText;
      }
    }
    let missingLoras = Array.isArray(serverMissingLoras) ? [...serverMissingLoras] : [];
    if (hasLoras && activeBox) {
      const loraRes = applyPresetLorasToBox(activeBox, clipLoras, {installedLoras});
      if (!missingLoras.length && loraRes.missingLoras.length) {
        missingLoras = loraRes.missingLoras;
      }
    }
    this.editor.commit?.();
    this.editor.host?.undoStep?.();
    this.editor.pictures?.render?.();
    this._setWarning(formatMissingLorasMessage(missingLoras));
    return true;
  }

  _finalizeApply(preset, {restoreFocus = false} = {}) {
    this._lastPresetTitle = preset.title || '';
    this._open = false;
    this._error = '';
    this._errorKind = null;
    this._saveSession++;
    this._unbindDocumentListeners();
    if (!this._bulk && typeof this.editor.renderPrompt === 'function') {
      this.editor.renderPrompt();
    } else if (this._bulk && typeof this.editor?.bulkInspector?.render === 'function') {
      this.editor.bulkInspector.render();
    } else {
      this.editor.promptMarks?.render?.();
      this.render();
    }
    this._focusManager.deactivate({restoreFocus: Boolean(restoreFocus && !this._destroyed)});
  }

  applyPreset(preset, {shotIndex = 0, restoreFocus = false, targetBoxes = null} = {}) {
    if (this._destroyed || this._applying) return false;
    if (this._isReadOnly() || !preset) return false;
    const lockState = this._targetLockState(targetBoxes);
    if (lockState.allLocked) {
      this._setWarning(lockState.message);
      this.editor?.notifyTrackLocked?.(lockState.message);
      this.editor?.bulkInspector?.setNotice?.(lockState.message, true);
      return false;
    }
    if (!this._bulk && !targetBoxes) {
      const video = this.editor?.video?.();
      if (!video) return false;
      if (this.editor?.promptDraftsReady?.() === false) {
        if (this._open) this.close();
        return false;
      }
    }

    const hasStyleImages = Array.isArray(preset.style_images) && preset.style_images.length > 0;
    const fetchImpl = this._presetFetch();
    if (hasStyleImages && fetchImpl) {
      return this._applyPresetWithMedia(preset, {shotIndex, restoreFocus, targetBoxes, fetchImpl});
    }

    const ok = this._applyFieldsAndLorasToTargets(preset, {shotIndex, targetBoxes});
    if (ok) {
      this._finalizeApply(preset, {restoreFocus});
    }
    return ok;
  }

  async _applyPresetWithMedia(preset, {shotIndex = 0, restoreFocus = false, targetBoxes = null, fetchImpl} = {}) {
    this._applying = true;
    this._error = '';
    this._errorKind = null;
    this._renderPopover();
    try {
      const res = await applyPromptPresetMedia(fetchImpl, {
        presetId: preset.id,
        timeline: this.editor?.state ?? {},
      });
      if (this._destroyed) return false;
      const remappedFields = res?.fields && typeof res.fields === 'object'
        ? res.fields
        : remapPresetFieldsSlots(preset.fields ?? {}, res?.slot_remap);
      const effectivePreset = {
        ...preset,
        fields: remappedFields,
        clip_loras: Array.isArray(res?.clip_loras) ? res.clip_loras : (preset.clip_loras ?? []),
      };
      const ok = this._applyFieldsAndLorasToTargets(effectivePreset, {
        shotIndex,
        targetBoxes,
        importedPictures: Array.isArray(res?.pictures) ? res.pictures : null,
        serverMissingLoras: Array.isArray(res?.missing_loras) ? res.missing_loras : null,
      });
      if (ok) {
        this._finalizeApply(preset, {restoreFocus});
      }
      return ok;
    } catch (err) {
      if (this._destroyed) return false;
      this._error = formatUserError(err, 'Could not apply moodboard.');
      this._errorKind = 'apply';
      this._renderPopover();
      return false;
    } finally {
      this._applying = false;
      if (!this._destroyed && this._open) this._renderPopover();
    }
  }

  async savePreset() {
    if (this._destroyed || this._saving || this._bulk) return false;
    const bar = this.els;
    const video = this.editor?.video?.();
    if (!bar || !video || this._isReadOnly()) return false;
    const title = bar.titleInput.value.trim();
    if (!title) {
      bar.saveStatus.setAttribute('role', 'alert');
      setText(bar.saveStatus, 'Enter a preset name.');
      bar.saveStatus.hidden = false;
      bar.titleInput.focus?.();
      return false;
    }
    const include = [...bar.groupChecks.entries()].filter(([, chk]) => chk.checked).map(([k]) => k);
    const fields = extractPresetFieldsFromClip(video, {shotIndex: 0, tags: this._tags(), include});
    const styleImages = [];
    for (const {chk, pic} of this._saveImageChecks.values()) {
      if (chk.checked) {
        styleImages.push({
          file: pic.file,
          title: pic.title,
          slot_hint: pic.slot_hint || pic.slot,
        });
      }
    }
    const clipLoras = bar.loraCheck.checked ? this._saveClipLoras.map(l => ({...l})) : [];
    if (!Object.keys(fields).length && !styleImages.length && !clipLoras.length) {
      const msg = this._hasSpec(video)
        ? 'Fill in at least one selected Style, Lighting, Camera, or Framing field, or select a style reference image or clip LoRA first.'
        : 'No extractable Style, Lighting, Camera, or Framing cues, style images, or clip LoRAs found on this clip.';
      bar.saveStatus.setAttribute('role', 'alert');
      setText(bar.saveStatus, msg);
      bar.saveStatus.hidden = false;
      return false;
    }
    const category = bar.catSelect.value || 'look';
    const description = bar.descInput.value.trim();
    const videoId = video.id;
    const saveSession = this._saveSession;
    this._saving = true;
    bar.confirmSaveBtn.disabled = true;
    bar.confirmSaveBtn.setAttribute?.('aria-busy', 'true');
    bar.saveStatus.setAttribute('role', 'status');
    setText(bar.saveStatus, '');
    bar.saveStatus.hidden = true;
    try {
      const payload = {title, category, description, fields};
      if (styleImages.length) payload.style_images = styleImages;
      if (clipLoras.length) payload.clip_loras = clipLoras;
      const data = await savePromptPreset(this._presetFetch(), payload);
      if (this._destroyed) return false;
      this._mutationSeq++;
      const saved = data?.preset;
      if (saved) {
        this._presets = [saved, ...this._presets.filter(p => p.id !== saved.id)];
      }
      const sameSession = this._videoId === videoId && this._saveSession === saveSession;
      if (sameSession) {
        if (saved) this._lastPresetTitle = saved.title;
        const switchedToBrowse = this._open && this._mode === 'save';
        if (switchedToBrowse) {
          this._mode = 'browse';
          this._scope = 'all';
        }
        this._error = '';
        this._errorKind = null;
        this._renderPopover();
        if (switchedToBrowse && this._open) {
          this.els.searchInput?.focus?.();
        }
      } else if (this._open && this._mode === 'browse') {
        this._renderPopover();
      }
      return true;
    } catch (err) {
      if (this._destroyed) return false;
      if (this._videoId === videoId && this._saveSession === saveSession) {
        bar.saveStatus.setAttribute('role', 'alert');
        setText(bar.saveStatus, formatUserError(err, 'Could not save prompt preset.'));
        bar.saveStatus.hidden = false;
      }
      return false;
    } finally {
      this._saving = false;
      if (!this._destroyed && this.els?.confirmSaveBtn) {
        this.els.confirmSaveBtn.removeAttribute?.('aria-busy');
        this.els.confirmSaveBtn.disabled = this._isReadOnly() || this._saving;
      }
    }
  }

  async deletePreset(preset, {viaKeyboard = false, buttonEl = null} = {}) {
    if (this._destroyed || !preset || preset.builtin || this._isReadOnly()) return false;
    if (this._deletingIds.has(preset.id)) return false;
    const rowsBefore = [...(this.els?.listEl?.childNodes ?? [])].filter(n => n?.dataset?.presetId);
    const prevIdx = rowsBefore.findIndex(r => r.dataset.presetId === preset.id);
    const result = await runAsyncAction({button: buttonEl, busyLabel: 'Deleting…'}, async () => {
      this._deletingIds.add(preset.id);
      if (this._open && this._mode !== 'save') this._renderList();
      try {
        await deletePromptPreset(this._presetFetch(), preset.id);
        this._deletingIds.delete(preset.id);
        if (this._destroyed) return false;
        this._mutationSeq++;
        this._presets = this._presets.filter(p => p.id !== preset.id);
        if (this._lastPresetTitle === preset.title) this._lastPresetTitle = '';
        this._error = '';
        this._errorKind = null;
        this._renderPopover();
        if (viaKeyboard && this._open && this._mode === 'browse') {
          const rowsAfter = [...(this.els?.listEl?.childNodes ?? [])].filter(n => n?.dataset?.presetId);
          if (rowsAfter.length) {
            const nextRow = rowsAfter[Math.min(Math.max(0, prevIdx), rowsAfter.length - 1)];
            const actionBtns = [...(nextRow?.childNodes?.[1]?.childNodes ?? [])].filter(b => !b.disabled);
            const focusTarget = actionBtns[1] || actionBtns[0] || this.els.searchInput;
            focusTarget?.focus?.();
          } else {
            this.els.searchInput?.focus?.();
          }
        }
        return true;
      } catch (err) {
        this._deletingIds.delete(preset.id);
        if (this._destroyed) return false;
        this._error = formatUserError(err, 'Could not delete prompt preset.');
        this._errorKind = 'delete';
        this._renderPopover();
        return false;
      }
    });
    return Boolean(result);
  }

  destroy() {
    this._destroyed = true;
    this._unbindDocumentListeners();
    this._focusManager?.deactivate({restoreFocus: false});
    this._scopeTablist?.destroy?.();
    this._scopeTablist = null;
    this._open = false;
    this._loading = false;
    this._error = '';
    this._errorKind = null;
    this._warning = '';
    this._saving = false;
    this._applying = false;
    this._deletingIds.clear();
    this._saveImageChecks.clear();
    this._saveClipLoras = [];
    this._presetsResource?.reset?.();
    this._presetsResource?.destroy?.();
    this._saveSession++;
    this._listSig = '';
  }
}
