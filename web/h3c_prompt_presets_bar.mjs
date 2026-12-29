// Shared Prompt Presets toolbar and popover controller for H3 Continuity Studio.
// Mounted by TimelineEditor directly below the Clip prompt header so both raw-text
// and structured Sections modes share a single presets control without duplication.

import {setText} from './h3c_dom.mjs?v=59dbfd6fe908';
import {formatUserError} from './h3c_copy.mjs?v=fd024fecd04d';
import {compilePromptSpec, normalizePromptSpec} from './h3c_prompt_spec.mjs?v=14ec68931b6a';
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
} from './h3c_prompt_presets.mjs?v=0ba9bc7cd86a';

const STYLE_ID = 'h3pf-presets-style';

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
.h3pf-presets-bar{position:relative;display:flex;align-items:center;gap:6px;margin:0 0 8px;min-width:0}
.h3pf-presets-bar [hidden]{display:none!important}
.h3pf-presets-bar :is(input,select,button):focus-visible{outline:2px solid #8fbcff;outline-offset:2px}
.h3pf-presets-bar input[type=checkbox]{width:auto}
.h3pf-presets-trigger{flex:1 1 auto;min-width:0;display:inline-flex;align-items:center;justify-content:space-between;gap:6px;padding:5px 9px;border:1px solid #3c4b66;border-radius:6px;background:#181c23;color:#e2e8f4;font-size:12px;font-weight:500;cursor:pointer;text-align:left}
.h3pf-presets-trigger:hover{background:#212733;border-color:#5b7bb0}
.h3pf-presets-trigger[aria-expanded=true]{border-color:#6ca0ff;background:#1f2735}
.h3pf-presets-trigger-label{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.h3pf-presets-save-btn{flex:none;white-space:nowrap}
.h3pf-presets-popover{position:absolute;left:0;right:0;top:calc(100% + 4px);z-index:40;display:flex;flex-direction:column;gap:8px;padding:10px;border:1px solid #3c4352;border-radius:8px;background:#1e222b;box-shadow:0 12px 28px rgba(0,0,0,.55)}
.h3pf-presets-search{width:100%;box-sizing:border-box;padding:6px 9px;border:1px solid #343b4a;border-radius:6px;background:#11141a;color:#e4e8f2;font-size:12px}
.h3pf-presets-search:focus{outline:none;border-color:#6ca0ff}
.h3pf-presets-tabs{display:flex;align-items:center;gap:4px;padding-bottom:6px;border-bottom:1px solid #2d3340}
.h3pf-presets-tab{padding:3px 9px;border:1px solid transparent;border-radius:5px;background:transparent;color:#a7b2c6;font-size:11px;font-weight:500;cursor:pointer}
.h3pf-presets-tab:hover{color:#e2e8f4;background:#272d3a}
.h3pf-presets-tab[aria-pressed=true]{background:#4d8eff;color:#051d47;font-weight:600}
.h3pf-presets-list{display:flex;flex-direction:column;gap:5px;max-height:220px;overflow-y:auto}
.h3pf-preset-row{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:7px 8px;border:1px solid #2e3442;border-radius:6px;background:#171b22}
.h3pf-preset-row:hover{border-color:#444f66}
.h3pf-preset-info{min-width:0;flex:1 1 auto;display:flex;flex-direction:column;gap:3px}
.h3pf-preset-title{font-size:12px;font-weight:600;color:#e5eaf5;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.h3pf-preset-badge{display:inline-flex;align-items:center;align-self:flex-start;padding:1px 6px;border-radius:4px;border:1px solid #353c4c;background:#12151b;color:#aeb8cc;font-size:10px;font-weight:500}
.h3pf-preset-actions{display:inline-flex;align-items:center;gap:4px;flex:none}
.h3pf-preset-empty{margin:4px 0;font-size:12px;color:#9ba6b8}
.h3pf-preset-save-form{display:flex;flex-direction:column;gap:7px}
.h3pf-preset-save-form label{display:flex;flex-direction:column;gap:3px;font-size:11px;color:#b8c2d4}
.h3pf-preset-save-form input[type=text],.h3pf-preset-save-form select{width:100%;box-sizing:border-box;padding:5px 8px;border:1px solid #343b4a;border-radius:5px;background:#11141a;color:#e4e8f2;font-size:12px}
.h3pf-preset-checks{display:flex;flex-wrap:wrap;gap:8px}
.h3pf-preset-checks label{flex-direction:row;align-items:center;gap:4px;font-size:11px;color:#d0d8e8;cursor:pointer}
.h3pf-preset-save-actions{display:flex;align-items:center;justify-content:flex-end;gap:6px;margin-top:2px}
.h3pf-preset-status{margin:0;font-size:11px;color:#f3b0a8}
`;
  document.head.append(node);
}

export class PromptPresetsBar {
  constructor(editor) {
    ensurePresetsStyle();
    this.editor = editor;
    this._presets = BUILTIN_PROMPT_PRESETS.map(p => ({...p, fields: {...p.fields}}));
    this._loaded = false;
    this._loading = false;
    this._open = false;
    this._mode = 'browse';
    this._scope = 'all';
    this._query = '';
    this._error = '';
    this._lastPresetTitle = '';
    this._listSig = '';
    this._videoId = undefined;
    this._outsideHandler = null;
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
    const root = el('div', 'h3pf-presets-bar');
    const trigger = el('button', 'h3pf-presets-trigger');
    trigger.type = 'button';
    trigger.setAttribute('aria-haspopup', 'dialog');
    trigger.setAttribute('aria-expanded', 'false');
    const triggerLabel = el('span', 'h3pf-presets-trigger-label', 'Presets');
    const triggerChevron = el('span', 'h3pf-presets-chevron', '▾');
    triggerChevron.setAttribute('aria-hidden', 'true');
    trigger.append(triggerLabel, triggerChevron);
    trigger.addEventListener('click', () => {
      if (this._open && this._mode === 'browse') {
        this.close();
      } else {
        this.open('browse');
      }
    });

    const saveBtn = button('Save as preset', () => {
      if (this._isReadOnly()) return;
      if (this._open && this._mode === 'save') {
        this.close();
      } else {
        this.open('save');
      }
    });
    saveBtn.classList.add('h3pf-presets-save-btn');
    saveBtn.title = 'Save active style, lighting, framing, and camera settings as a reusable workspace preset';

    const popover = el('div', 'h3pf-presets-popover');
    popover.setAttribute('role', 'dialog');
    popover.setAttribute('aria-label', 'Prompt presets');
    popover.hidden = true;
    root.addEventListener('keydown', (event) => {
      if (this._open && event.key === 'Escape') {
        event.preventDefault?.();
        event.stopPropagation?.();
        this.close();
        trigger.focus?.();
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
    for (const [scopeKey, scopeLabel] of [['all', 'All'], ['workspace', 'Workspace'], ['builtin', 'Built-in']]) {
      const tabBtn = el('button', 'h3pf-presets-tab', scopeLabel);
      tabBtn.type = 'button';
      tabBtn.dataset.scope = scopeKey;
      tabBtn.setAttribute('aria-pressed', scopeKey === 'all' ? 'true' : 'false');
      tabBtn.addEventListener('click', () => {
        this._scope = scopeKey;
        this._renderPopover();
      });
      scopeBtns.set(scopeKey, tabBtn);
      scopeTabs.append(tabBtn);
    }

    const listEl = el('div', 'h3pf-presets-list');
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
    descInput.setAttribute('aria-label', 'Preset description');
    descLabel.append(descInput);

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
    const cancelSaveBtn = button('Cancel', () => this.close());
    const confirmSaveBtn = button('Save preset', () => this.savePreset());
    confirmSaveBtn.classList.add('h3ct-primary');
    saveActions.append(cancelSaveBtn, confirmSaveBtn);
    saveForm.append(titleLabel, catLabel, descLabel, checksWrap, saveStatus, saveActions);

    const statusEl = el('p', 'h3pf-preset-status', '');
    statusEl.setAttribute('role', 'status');
    statusEl.hidden = true;

    popover.append(browseWrap, saveForm, statusEl);
    root.append(trigger, saveBtn, popover);
    return {
      root, trigger, triggerLabel, saveBtn, popover, browseWrap, searchInput, scopeBtns, listEl,
      saveForm, titleInput, catSelect, descInput, groupChecks, saveStatus, confirmSaveBtn, cancelSaveBtn, statusEl,
    };
  }

  _bindOutsideClick() {
    if (this._outsideHandler || typeof document === 'undefined' || typeof document.addEventListener !== 'function') return;
    this._outsideHandler = (event) => {
      if (!this._open) return;
      if (typeof this.root.contains === 'function' && this.root.contains(event?.target)) return;
      this.close();
    };
    document.addEventListener('pointerdown', this._outsideHandler, true);
  }

  _unbindOutsideClick() {
    if (!this._outsideHandler) return;
    if (typeof document !== 'undefined' && typeof document.removeEventListener === 'function') {
      document.removeEventListener('pointerdown', this._outsideHandler, true);
    }
    this._outsideHandler = null;
  }

  async refresh({force = false} = {}) {
    if (this._loading) return;
    if (this._loaded && !force) return;
    const fetchImpl = this._presetFetch();
    if (!fetchImpl) {
      this._loaded = true;
      this._renderPopover();
      return;
    }
    this._loading = true;
    try {
      const data = await fetchPromptPresets(fetchImpl);
      if (Array.isArray(data?.presets)) {
        this._presets = data.presets;
      }
      this._loaded = true;
      this._error = '';
    } catch (err) {
      this._error = formatUserError(err, 'Could not load workspace presets.');
    } finally {
      this._loading = false;
      this._renderPopover();
    }
  }

  open(mode = 'browse') {
    if (mode === 'save' && this._isReadOnly()) return;
    this._open = true;
    this._mode = mode;
    this._error = '';
    this._bindOutsideClick();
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
      setText(bar.saveStatus, '');
      bar.saveStatus.hidden = true;
    }
    this._renderPopover();
    this.refresh({force: mode === 'browse'});
    if (mode === 'save') this.els.titleInput.focus?.();
    else this.els.searchInput.focus?.();
  }

  close() {
    this._open = false;
    this._error = '';
    this._unbindOutsideClick();
    this._renderPopover();
  }

  render() {
    const video = this.editor?.video?.();
    if (!video) {
      this.root.hidden = true;
      if (this._open) this.close();
      return;
    }
    this.root.hidden = false;
    if (this._videoId !== undefined && this._videoId !== video.id) {
      this._lastPresetTitle = '';
      if (this._open) this.close();
    }
    this._videoId = video.id;
    this._renderPopover();
  }

  _renderPopover() {
    const bar = this.els;
    const readOnly = this._isReadOnly();
    setText(bar.triggerLabel, this._lastPresetTitle ? `Presets: ${this._lastPresetTitle}` : 'Presets');
    bar.trigger.setAttribute('aria-expanded', String(this._open));
    bar.saveBtn.disabled = readOnly;
    bar.popover.hidden = !this._open;
    if (!this._open) return;

    const isSave = this._mode === 'save' && !readOnly;
    bar.browseWrap.hidden = isSave;
    bar.saveForm.hidden = !isSave;
    bar.confirmSaveBtn.disabled = readOnly;
    setText(bar.statusEl, this._error);
    bar.statusEl.hidden = !this._error;

    for (const [scopeKey, tabBtn] of bar.scopeBtns.entries()) {
      tabBtn.setAttribute('aria-pressed', scopeKey === this._scope ? 'true' : 'false');
    }
    if (!isSave) this._renderList();
  }

  _renderList() {
    const bar = this.els;
    const readOnly = this._isReadOnly();
    const items = filterPresets(this._presets, {q: this._query, scope: this._scope});
    const sig = JSON.stringify([
      readOnly,
      items.map(p => [p.id, p.title, p.description ?? '', Boolean(p.builtin), p.updated ?? 0, p.fields ?? null, presetFieldBadges(p.fields)]),
    ]);
    if (sig === this._listSig && (bar.listEl.childNodes?.length ?? 0) > 0) return;
    this._listSig = sig;
    bar.listEl.replaceChildren();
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
      const livePreset = () => this._presets.find(p => p.id === presetId) || preset;
      const actions = el('div', 'h3pf-preset-actions');
      const applyBtn = button('Apply', () => this.applyPreset(livePreset()));
      applyBtn.disabled = readOnly;
      applyBtn.title = readOnly ? 'Timeline is read-only' : `Apply "${preset.title}" look fields to this clip`;
      actions.append(applyBtn);

      if (!preset.builtin) {
        const delBtn = button('Delete', () => this.deletePreset(livePreset()));
        delBtn.disabled = readOnly;
        delBtn.title = readOnly ? 'Timeline is read-only' : `Delete workspace preset "${preset.title}"`;
        actions.append(delBtn);
      }
      row.append(info, actions);
      bar.listEl.append(row);
    }
  }

  applyPreset(preset, {shotIndex = 0} = {}) {
    const video = this.editor?.video?.();
    if (!video || this._isReadOnly() || !preset) return false;
    if (this.editor?.promptDraftsReady?.() === false) return false;
    let ok = false;
    if (this._hasSpec(video)) {
      const nextSpec = applyPresetToSpec(normalizePromptSpec(video.prompt_spec), preset, {shotIndex});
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
      this._unbindOutsideClick();
      if (typeof this.editor.renderPrompt === 'function') {
        this.editor.renderPrompt();
      } else {
        this.editor.promptMarks?.render?.();
        this.render();
      }
    }
    return ok;
  }

  async savePreset() {
    const bar = this.els;
    const video = this.editor?.video?.();
    if (!bar || !video || this._isReadOnly()) return false;
    const title = bar.titleInput.value.trim();
    if (!title) {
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
      setText(bar.saveStatus, msg);
      bar.saveStatus.hidden = false;
      return false;
    }
    const category = bar.catSelect.value || 'look';
    const description = bar.descInput.value.trim();
    bar.confirmSaveBtn.disabled = true;
    setText(bar.saveStatus, '');
    bar.saveStatus.hidden = true;
    try {
      const data = await savePromptPreset(this._presetFetch(), {title, category, description, fields});
      const saved = data?.preset;
      if (saved) {
        this._presets = [saved, ...this._presets.filter(p => p.id !== saved.id)];
        this._lastPresetTitle = saved.title;
      }
      this._mode = 'browse';
      this._scope = 'all';
      this._error = '';
      this._renderPopover();
      return true;
    } catch (err) {
      setText(bar.saveStatus, formatUserError(err, 'Could not save prompt preset.'));
      bar.saveStatus.hidden = false;
      return false;
    } finally {
      bar.confirmSaveBtn.disabled = this._isReadOnly();
    }
  }

  async deletePreset(preset) {
    if (!preset || preset.builtin || this._isReadOnly()) return false;
    try {
      await deletePromptPreset(this._presetFetch(), preset.id);
      this._presets = this._presets.filter(p => p.id !== preset.id);
      if (this._lastPresetTitle === preset.title) this._lastPresetTitle = '';
      this._error = '';
      this._renderPopover();
      return true;
    } catch (err) {
      this._error = formatUserError(err, 'Could not delete prompt preset.');
      this._renderPopover();
      return false;
    }
  }

  destroy() {
    this._unbindOutsideClick();
    this._open = false;
    this._listSig = '';
  }
}
