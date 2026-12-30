// Shared Prompt Presets toolbar and popover controller for H3 Continuity Studio.
// Mounted by TimelineEditor directly below the Clip prompt header so both raw-text
// and structured Sections modes share a single presets control without duplication.

import {setText} from './h3c_dom.mjs?v=59dbfd6fe908';
import {bindLabeledControl, bindTablist} from './h3c_a11y.mjs?v=07682f0adb7b';
import {createModalFocusManager} from './h3c_focus_trap.mjs?v=b350e23a78be';
import {formatUserError} from './h3c_copy.mjs?v=d89bc6b31170';
import {createAsyncResource, renderAsyncStatus, runAsyncAction} from './h3c_async.mjs?v=7a073b12620f';
import {compilePromptSpec, createEmptyPromptSpec, normalizePromptSpec} from './h3c_prompt_spec.mjs?v=14ec68931b6a';
import {
  BUILTIN_PROMPT_PRESETS,
  PRESET_CATEGORIES,
  applyPresetToLegacyPrompt,
  applyPresetToSpec,
  deletePromptPreset,
  extractPresetFieldsFromClip,
  fetchPromptPresets,
  filterPresets,
  presetFieldBadges,
  savePromptPreset,
} from './h3c_prompt_presets.mjs?v=3b00b998a039';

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
.h3pf-presets-list{display:flex;flex-direction:column;gap:5px;max-height:220px;overflow-y:auto}
.h3pf-preset-row{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;padding:7px 8px;border:1px solid var(--h3c-border-control,#6b768c);border-radius:var(--h3c-control-radius,6px);background:var(--h3c-surface-low,#181c23)}
.h3pf-preset-row:hover{border-color:var(--h3c-state-active-border,#5b84c9)}
.h3pf-preset-info{min-width:0;flex:1 1 120px;display:flex;flex-direction:column;gap:3px}
.h3pf-preset-title{font-size:12px;font-weight:600;color:var(--h3c-text-strong,#f0f3f8);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.h3pf-preset-badge{display:inline-flex;align-items:center;align-self:flex-start;max-width:100%;padding:1px 6px;border-radius:4px;border:1px solid var(--h3c-border-control,#6b768c);background:var(--h3c-surface-recessed,#12151b);color:var(--h3c-text-muted,#9ca5b5);font-size:10px;font-weight:500;white-space:normal;overflow-wrap:anywhere}
.h3pf-preset-actions{display:inline-flex;flex-wrap:wrap;align-items:center;gap:4px;flex:none}
.h3pf-preset-actions button,.h3pf-preset-save-actions button{min-height:var(--h3c-target-min,24px);box-sizing:border-box}
.h3pf-preset-empty{margin:4px 0;font-size:12px;color:var(--h3c-text-muted,#9ca5b5)}
.h3pf-preset-save-form{display:flex;flex-direction:column;gap:7px}
.h3pf-preset-save-form label{display:flex;flex-direction:column;gap:3px;font-size:11px;color:var(--h3c-text-muted,#9ca5b5)}
.h3pf-preset-save-form input[type=text],.h3pf-preset-save-form select{width:100%;min-height:var(--h3c-target-min,24px);box-sizing:border-box;padding:5px 8px;border:1px solid var(--h3c-border-control,#6b768c);border-radius:5px;background:var(--h3c-surface-recessed,#12151b);color:var(--h3c-text,#dfe3ea);font-size:12px}
.h3pf-preset-checks{display:flex;flex-wrap:wrap;gap:8px}
.h3pf-preset-checks label{flex-direction:row;align-items:center;gap:4px;font-size:11px;color:var(--h3c-text,#dfe3ea);cursor:pointer}
.h3pf-preset-save-actions{display:flex;flex-wrap:wrap;align-items:center;justify-content:flex-end;gap:6px;margin-top:2px}
.h3pf-preset-status{margin:0;font-size:11px;color:#f3b0a8}
@media (pointer: coarse){
  .h3pf-presets-trigger,.h3pf-presets-save-btn,.h3pf-presets-search,.h3pf-presets-tab,.h3pf-preset-actions button,.h3pf-preset-save-actions button,.h3pf-preset-save-form input[type=text],.h3pf-preset-save-form select{min-height:var(--h3c-target-coarse,44px)}
  .h3pf-presets-tab,.h3pf-preset-actions button,.h3pf-preset-save-actions button{min-width:var(--h3c-target-coarse,44px)}
}
@media (forced-colors: active){
  .h3pf-presets-popover{border-color:CanvasText;background:Canvas;color:CanvasText}
  .h3pf-presets-trigger,.h3pf-presets-search,.h3pf-preset-row,.h3pf-preset-badge,.h3pf-preset-save-form input[type=text],.h3pf-preset-save-form select{border-color:ButtonBorder}
  .h3pf-presets-tab[aria-selected=true]{border-color:Highlight;background:Highlight;color:HighlightText;forced-color-adjust:none}
  .h3pf-presets-bar :is(input,select,button):focus-visible{outline:2px solid Highlight;outline-offset:2px}
}
`;
  document.head.append(node);
}

export class PromptPresetsBar {
  constructor(editor) {
    ensurePresetsStyle();
    this.editor = editor;
    this._uid = ++nextBarId;
    this._presets = BUILTIN_PROMPT_PRESETS.map(p => ({...p, fields: {...p.fields}}));
    this._loaded = false;
    this._loading = false;
    this._open = false;
    this._mode = 'browse';
    this._scope = 'all';
    this._query = '';
    this._error = '';
    this._errorKind = null;
    this._lastPresetTitle = '';
    this._listSig = '';
    this._videoId = undefined;
    this._destroyed = false;
    this._mutationSeq = 0;
    this._saveSession = 0;
    this._saving = false;
    this._deletingIds = new Set();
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

  _build() {
    const prefix = `h3pf-presets-${this._uid}`;
    const popoverId = `${prefix}-popover`;

    const root = el('div', 'h3pf-presets-bar');
    const trigger = el('button', 'h3pf-presets-trigger');
    trigger.type = 'button';
    trigger.setAttribute('aria-haspopup', 'dialog');
    trigger.setAttribute('aria-expanded', 'false');
    trigger.setAttribute('aria-controls', popoverId);
    const triggerLabel = el('span', 'h3pf-presets-trigger-label', 'Presets');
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

    const saveBtn = button('Save as preset', () => {
      if (this._isReadOnly()) return;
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
    saveBtn.title = 'Save active style, lighting, framing, and camera settings as a reusable workspace preset';

    const popover = el('div', 'h3pf-presets-popover');
    popover.id = popoverId;
    popover.setAttribute('role', 'dialog');
    popover.setAttribute('aria-modal', 'true');
    popover.setAttribute('aria-label', 'Prompt presets');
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
    searchInput.placeholder = 'Search presets...';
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
    const titleLabel = el('label', null, 'Preset name');
    const titleInput = el('input');
    titleInput.type = 'text';
    titleInput.placeholder = 'e.g. Warm Golden Hour';
    titleInput.setAttribute('aria-label', 'Preset name');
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
    descInput.placeholder = 'Short note about this look';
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

    const saveStatus = el('p', 'h3pf-preset-status', '');
    saveStatus.setAttribute('role', 'status');
    saveStatus.hidden = true;

    const saveActions = el('div', 'h3pf-preset-save-actions');
    const cancelSaveBtn = button('Cancel', () => this.close({restoreFocus: true}));
    const confirmSaveBtn = button('Save preset', () => this.savePreset());
    confirmSaveBtn.classList.add('h3ct-primary');
    saveActions.append(cancelSaveBtn, confirmSaveBtn);
    saveForm.append(titleLabel, catLabel, descLabel, checksWrap, saveStatus, saveActions);

    const statusEl = el('p', 'h3pf-preset-status', '');
    statusEl.hidden = true;

    popover.append(browseWrap, saveForm, statusEl);
    root.append(trigger, saveBtn, popover);
    return {
      root, trigger, triggerLabel, saveBtn, popover, browseWrap, searchInput, scopeTabs, scopeBtns, listEl,
      saveForm, titleInput, catSelect, descInput, groupChecks, saveStatus, confirmSaveBtn, cancelSaveBtn, statusEl,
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

  open(mode = 'browse') {
    if (this._destroyed) return;
    if (mode === 'save' && this._isReadOnly()) return;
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

  render() {
    if (this._destroyed) return;
    const video = this.editor?.video?.();
    if (!video) {
      this.root.hidden = true;
      if (this._open || this._outsideHandler || this._escapeHandler) this.close();
      return;
    }
    this.root.hidden = false;
    if (this._videoId !== undefined && this._videoId !== video.id) {
      this._lastPresetTitle = '';
      this._saveSession++;
      if (this._open) this.close();
    }
    this._videoId = video.id;
    this._renderPopover();
  }

  _renderPopover() {
    if (this._destroyed) return;
    const bar = this.els;
    const readOnly = this._isReadOnly();
    if (readOnly && this._mode === 'save') {
      this._mode = 'browse';
      this._saveSession++;
    }
    const isSave = this._open && this._mode === 'save' && !readOnly;
    const isBrowse = this._open && !isSave;
    setText(bar.triggerLabel, this._lastPresetTitle ? `Presets: ${this._lastPresetTitle}` : 'Presets');
    bar.trigger.setAttribute('aria-expanded', String(isBrowse));
    bar.saveBtn.setAttribute('aria-expanded', String(isSave));
    bar.saveBtn.disabled = readOnly;
    bar.popover.hidden = !this._open;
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
        role: this._errorKind === 'delete' ? 'alert' : 'status',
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
    const items = filterPresets(this._presets, {q: this._query, scope: this._scope});
    const sig = JSON.stringify([
      readOnly,
      Boolean(this._loading),
      items.map(p => [
        p.id, p.title, p.description ?? '', Boolean(p.builtin), p.updated ?? 0,
        p.fields ?? null, presetFieldBadges(p.fields), this._deletingIds.has(p.id),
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
      const badgeEl = el('span', 'h3pf-preset-badge', presetFieldBadges(preset.fields));
      info.append(titleEl, badgeEl);

      const presetId = preset.id;
      const presetName = String(preset.title ?? '').trim() || 'preset';
      const livePreset = () => this._presets.find(p => p.id === presetId) || preset;
      const actions = el('div', 'h3pf-preset-actions');
      const applyBtn = button('Apply', (event) => {
        const viaKeyboard = !(Number(event?.detail) > 0);
        this.applyPreset(livePreset(), {restoreFocus: viaKeyboard});
      });
      applyBtn.disabled = readOnly;
      applyBtn.setAttribute('aria-label', `Apply ${presetName}`);
      applyBtn.title = readOnly ? 'Timeline is read-only' : `Apply "${preset.title}" look fields to this clip`;
      actions.append(applyBtn);

      if (!preset.builtin) {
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

  applyPreset(preset, {shotIndex = 0, restoreFocus = false} = {}) {
    if (this._destroyed) return false;
    const video = this.editor?.video?.();
    if (!video || this._isReadOnly() || !preset) return false;
    if (this.editor?.promptDraftsReady?.() === false) {
      if (this._open) this.close();
      return false;
    }
    const useSpec = this._hasSpec(video) || (!this.editor?.rawPrompt && !String(video.prompt ?? '').trim());
    let ok = false;
    if (useSpec) {
      const baseSpec = this._hasSpec(video)
        ? normalizePromptSpec(video.prompt_spec)
        : createEmptyPromptSpec({advanced: this.editor?.promptForm?.advancedPins?.get?.(video.id) === true});
      const nextSpec = applyPresetToSpec(baseSpec, preset, {shotIndex});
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
      const nextText = applyPresetToLegacyPrompt(source, preset, {shot: shotIndex + 1, tags: this._tags()});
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
    if (ok) {
      this._lastPresetTitle = preset.title || '';
      this._open = false;
      this._error = '';
      this._errorKind = null;
      this._saveSession++;
      this._unbindDocumentListeners();
      if (typeof this.editor.renderPrompt === 'function') {
        this.editor.renderPrompt();
      } else {
        this.editor.promptMarks?.render?.();
        this.render();
      }
      this._focusManager.deactivate({restoreFocus: Boolean(restoreFocus && !this._destroyed)});
    }
    return ok;
  }

  async savePreset() {
    if (this._destroyed || this._saving) return false;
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
    if (!Object.keys(fields).length) {
      const msg = this._hasSpec(video)
        ? 'Fill in at least one selected Style, Lighting, Camera, or Framing field on this clip first.'
        : 'No extractable Style, Lighting, Camera, or Framing cues found in this raw prompt. Add cue lines (for example Style: or Lighting:) first.';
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
      const data = await savePromptPreset(this._presetFetch(), {title, category, description, fields});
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
    this._saving = false;
    this._deletingIds.clear();
    this._presetsResource?.reset?.();
    this._presetsResource?.destroy?.();
    this._saveSession++;
    this._listSig = '';
  }
}
