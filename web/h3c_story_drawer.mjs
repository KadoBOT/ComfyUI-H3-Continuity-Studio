// Studio-native Story Drawer for Magnetic Cut: Brief (Premise, Rules, Idea images, Story format ComboField / Templates),
// AI Source ([ComfyUI node | API endpoint] + MiniMax H3 50-layer CLIP hint), Living Outline CRUD with per-clip beats
// and non-destructive downstream ripple, plus Continuity notes & check. Zero raw fetch bypasses.
import {setText} from './h3c_dom.mjs?v=584a9bf55653';
import {decorateIcon} from './h3c_icons.mjs?v=951ac31ac8a3';
import {createComboField} from './h3c_combo_field.mjs?v=d97c2ea8834d';
import {STORY_FORMATS} from './h3c_presets.mjs?v=66b78c1439bb';
import {templateRow} from './h3c_templates.mjs?v=f06546885f92';
import * as model from './h3c_timeline_model.mjs?v=cc7e1fa1bbbb';
import * as tracks from './h3c_tracks.mjs?v=7ca9b2420dfa';

const STYLE_ID = 'h3sd-style';
const CLIP_HINT = "MiniMax H3's CLIP is truncated at layer 50 and cannot generate text — wire a generative CLIP (such as Qwen3-VL or Gemma 3/4) into Generate Text.";
const CSS = `
.h3sd-root { display: flex; flex-direction: column; gap: 12px; min-width: 0; }
.h3sd-root.is-expanded { display: grid; grid-template-columns: minmax(260px, 1fr) minmax(260px, 1.15fr); gap: 16px; align-items: start; }
@media (max-width: 1079px) { .h3sd-root.is-expanded { grid-template-columns: minmax(0, 1fr); } }
.h3sd-col { display: flex; flex-direction: column; gap: 12px; min-width: 0; }
.h3sd-section { display: flex; flex-direction: column; gap: 6px; padding-top: 10px; border-top: 1px solid var(--h3m-hairline, rgba(234,234,239,.09)); min-width: 0; }
.h3sd-section:first-child { border-top: 0; padding-top: 0; }
.h3sd-heading { margin: 0; font-size: 0.8125rem; font-weight: 600; color: var(--h3m-ink, #EAEAEF); }
.h3sd-actions { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.h3sd-target-field { display: inline-flex; align-items: center; gap: 6px; font-size: 0.75rem; color: var(--h3m-ink-muted, #9595A3); }
.h3sd-field { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.h3sd-label { font-size: 0.75rem; color: var(--h3m-ink-muted, #9595A3); }
.h3sd-seg { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 2px; padding: 2px; border-radius: 8px; background: var(--h3m-canvas, #151518); }
.h3sd-seg button { min-height: 30px; border: 0; border-radius: 6px; background: transparent; color: var(--h3m-ink-muted, #9595A3); font-size: 0.75rem; font-weight: 500; cursor: pointer; }
.h3sd-seg button[aria-pressed="true"] { background: var(--h3m-elevated, #28282E); color: var(--h3m-ink, #EAEAEF); }
.h3sd-clip-hint { margin: 0; padding: 6px 8px; border-radius: 6px; background: var(--h3m-canvas, #151518); color: var(--h3m-ink-muted, #9595A3); font-size: 0.75rem; line-height: 1.45; }
.h3sd-outline-list { display: flex; flex-direction: column; gap: 8px; }
.h3sd-beat-row { display: flex; flex-direction: column; gap: 6px; padding: 8px; border-radius: 8px; background: var(--h3m-canvas, #151518); }
.h3sd-beat-head { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.h3sd-beat-num { font-size: 0.75rem; font-weight: 600; color: var(--h3m-ink, #EAEAEF); font-variant-numeric: tabular-nums; margin-right: auto; cursor: pointer; background: transparent; border: 0; padding: 2px 4px; }
.h3sd-beat-num:hover { color: var(--h3m-signal, #2AA9A1); }
.h3sd-beat-controls { display: inline-flex; gap: 3px; }
.h3sd-beat-controls button { display: inline-flex; align-items: center; justify-content: center; min-height: 26px; padding: 2px 6px; font-size: 0.75rem; }
.h3sd-beat-controls button svg, .h3sd-idea-thumb button svg { width: 14px; height: 14px; display: block; }
.h3sd-idea-grid { display: flex; flex-wrap: wrap; gap: 8px; }
.h3sd-idea-item { display: flex; flex-direction: column; gap: 3px; width: 68px; min-width: 0; }
.h3sd-idea-thumb { position: relative; width: 68px; height: 64px; border-radius: 6px; overflow: hidden; background: var(--h3m-canvas, #151518); }
.h3sd-idea-thumb img { width: 100%; height: 100%; object-fit: cover; display: block; }
.h3sd-idea-thumb button { position: absolute; top: 2px; right: 2px; display: inline-flex; align-items: center; justify-content: center; min-height: 20px; padding: 2px; font-size: 0.7rem; }
.h3sd-idea-name { font-size: 0.6875rem; color: var(--h3m-ink-muted, #9595A3); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.h3sd-check-row { display: inline-flex; align-items: center; gap: 6px; font-size: 0.75rem; color: var(--h3m-ink-muted, #9595A3); }
.h3sd-check-row input[type="checkbox"] { width: auto; min-height: 0; margin: 0; }
.h3sd-key-meta { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.h3sd-key-meta .h3cx-note { margin: 0; }
.h3sd-ripple-notes { display: flex; flex-direction: column; gap: 6px; padding: 8px; border-radius: 8px; background: var(--h3m-canvas, #151518); }
.h3sd-ripple-notes .h3cx-note { margin: 0; }
.h3sd-ripple-notes button { align-self: flex-start; }
`;

function injectStyle() {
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

function btn(text, title, onClick, className = '') {
  const node = el('button', `h3ct-button ${className}`.trim(), text);
  node.type = 'button';
  if (title) node.title = title;
  node.addEventListener('click', (event) => {
    event.preventDefault();
    onClick();
  });
  return node;
}

export class StoryDrawer {
  constructor() {
    injectStyle();
    this.root = el('div', 'h3sd-root');
    this.expanded = false;
    this._ctx = {};
    this._state = null;
    this._templateHost = null;
    this._templateProjectKey = null;
    this._templateRowEl = null;
    this._backend = 'comfy_node';
    this._userToggledBackend = null;
    this._busy = false;
    this._savedHosts = [];
    this._settingsHost = null;
    this._settingsHasKey = false;

    this.briefCol = el('div', 'h3sd-col');
    this.outlineCol = el('div', 'h3sd-col');
    this.root.append(this.briefCol, this.outlineCol);

    // Status line
    this.statusEl = el('p', 'h3cx-note');
    this.statusEl.setAttribute('aria-live', 'polite');

    // Brief fields (Premise & Rules are pure free-text; Story format uses ComboField)
    this.titleInput = Object.assign(el('input'), {type: 'text', placeholder: 'Untitled story'});
    this.titleInput.setAttribute('aria-label', 'Story title');
    this.titleInput.addEventListener('input', () => this._typeStory('title', this.titleInput.value));
    this.titleInput.addEventListener('change', () => this._updateStory('title', this.titleInput.value));

    this.premiseInput = el('textarea');
    this.premiseInput.rows = 3;
    this.premiseInput.placeholder = 'What is the story about? Characters, setting, conflict…';
    this.premiseInput.setAttribute('aria-label', 'Story premise');
    this.premiseInput.addEventListener('input', () => this._typeStory('premise', this.premiseInput.value));
    this.premiseInput.addEventListener('change', () => this._updateStory('premise', this.premiseInput.value));

    this.rulesInput = el('textarea');
    this.rulesInput.rows = 2;
    this.rulesInput.placeholder = 'Optional style direction, pacing or continuity rules…';
    this.rulesInput.setAttribute('aria-label', 'Story rules');
    this.rulesInput.addEventListener('input', () => this._typeStory('rules', this.rulesInput.value));
    this.rulesInput.addEventListener('change', () => this._updateStory('rules', this.rulesInput.value));

    this.formatCombo = createComboField({
      label: 'Story format',
      placeholder: 'Choose or type a story format…',
      options: STORY_FORMATS,
      ariaLabel: 'Story format',
      onChange: (val) => {
        if (this.formatCombo._filtering) this._typeStory('format', val);
        else this._updateStory('format', val);
      },
    });
    this.formatCombo.input.addEventListener('change', () => this._updateStory('format', this.formatCombo.value));

    this.templateSlot = el('div', 'h3sd-field');
    this.ideaGrid = el('div', 'h3sd-idea-grid');
    this.addIdeaBtn = btn('Add idea image', 'Upload a mood/concept image for Story writing', () => this._pickIdeaImage());

    // AI Source toggle: [ComfyUI node | API endpoint] + 50-layer CLIP hint
    this.backendNote = el('p', 'h3cx-note', 'AI backend: ComfyUI Generate Text node (when wired) or HTTP endpoint.');
    this.comfyBtn = btn('ComfyUI node', 'Use the Generate Text node wired to H3C_Timeline.text_generator', () => this._setBackend('comfy_node'));
    this.apiBtn = btn('API endpoint', 'Use an OpenAI-compatible HTTP endpoint', () => this._setBackend('http'));
    const seg = el('div', 'h3sd-seg');
    seg.setAttribute('role', 'group');
    seg.setAttribute('aria-label', 'AI source');
    seg.append(this.comfyBtn, this.apiBtn);
    this.clipHint = el('p', 'h3sd-clip-hint', CLIP_HINT);

    this.apiFields = el('div', 'h3sd-col');
    this.urlInput = Object.assign(el('input'), {type: 'text', placeholder: 'http://localhost:1234/v1'});
    this.urlInput.setAttribute('aria-label', 'API URL');
    this.urlInput.addEventListener('input', () => this._syncKeyStatus());
    this.modelInput = Object.assign(el('input'), {type: 'text', placeholder: 'Model ID'});
    this.modelInput.setAttribute('aria-label', 'API model');
    this.keyInput = Object.assign(el('input'), {type: 'password', placeholder: 'API key (saved by host)'});
    this.keyInput.setAttribute('aria-label', 'API key');
    this.keyStatus = el('p', 'h3cx-note', 'No API key saved');
    this.forgetKeyBtn = btn('Forget key', 'Remove the saved API key for this host', () => this._forgetApiKey());
    this.forgetKeyBtn.hidden = true;
    const keyMeta = el('div', 'h3sd-key-meta');
    keyMeta.append(this.keyStatus, this.forgetKeyBtn);
    this.picturesInput = this.sendPicturesInput = Object.assign(el('input'), {type: 'checkbox'});
    this.thinkingInput = Object.assign(el('input'), {type: 'checkbox'});
    const picCheck = el('label', 'h3sd-check-row');
    picCheck.append(this.picturesInput, el('span', null, 'Send pictures'));
    const thinkCheck = el('label', 'h3sd-check-row');
    thinkCheck.append(this.thinkingInput, el('span', null, 'Thinking'));
    this.saveAiBtn = btn('Save AI settings', 'Save Studio AI backend settings', () => this._saveAiSettings());
    const apiOptionsRow = el('div', 'h3sd-actions');
    apiOptionsRow.append(picCheck, thinkCheck);
    this.apiFields.append(
      this._wrap('API URL', this.urlInput),
      this._wrap('Model', this.modelInput),
      this._wrap('API key', this.keyInput),
      keyMeta,
      apiOptionsRow,
    );

    // Outline controls & rows
    this.secondsInput = Object.assign(el('input', 'h3ct-number'), {
      type: 'number',
      min: '0',
      max: '600',
      step: '5',
      value: '0',
      placeholder: 'Auto',
    });
    this.secondsInput.setAttribute('aria-label', 'Target duration seconds');
    this.secondsInput.title = 'Target total duration in seconds (0 = automatic, up to 600s)';
    this.secondsInput.style.width = '76px';
    this.secondsField = el('label', 'h3sd-target-field');
    this.secondsField.append(el('span', null, 'Target (s)'), this.secondsInput);
    this.outlineBtn = btn('Generate outline', 'Outline living per-clip beats from premise and rules', () => this._runOutline(), 'h3ct-primary');
    this.rippleBtn = btn('Update downstream', 'Rewrite eligible AI-owned unrendered clips after the selected clip', () => this._runRipple());
    this.cancelBtn = btn('Cancel', 'Cancel running story job', () => this._ctx.host?.cancelStoryJob?.());
    this.cancelBtn.hidden = true;
    this.outlineList = el('div', 'h3sd-outline-list');
    this.rippleNotesEl = el('div', 'h3sd-ripple-notes');
    this.rippleNotesEl.hidden = true;

    // Continuity notes & check
    this.notesInput = el('textarea');
    this.notesInput.rows = 3;
    this.notesInput.placeholder = 'Continuity notes carried across clips…';
    this.notesInput.setAttribute('aria-label', 'Continuity notes');
    this.notesInput.addEventListener('input', () => this._typeStory('continuity_notes', this.notesInput.value));
    this.notesInput.addEventListener('change', () => this._updateStory('continuity_notes', this.notesInput.value));
    this.checkBtn = btn('Check rendered clips', 'Run vision continuity check on rendered clips', () => this._runCheck());

    this.inputs = {
      title: this.titleInput,
      premise: this.premiseInput,
      rules: this.rulesInput,
      continuity_notes: this.notesInput,
    };

    const section = (title, ...children) => {
      const wrap = el('section', 'h3sd-section');
      wrap.append(el('h3', 'h3sd-heading', title), ...children);
      return wrap;
    };

    const ideaSection = section('Idea images', this.ideaGrid, this.addIdeaBtn);
    const aiSection = section('AI source', seg, this.backendNote, this.clipHint, this.apiFields, this.saveAiBtn);
    const briefSection = section(
      'Story brief',
      this._wrap('Title', this.titleInput),
      this._wrap('Premise', this.premiseInput),
      this._wrap('Story rules', this.rulesInput),
      this.formatCombo.root,
      this.templateSlot,
    );
    const outlineActions = el('div', 'h3sd-actions');
    outlineActions.append(this.outlineBtn, this.secondsField, this.rippleBtn, this.cancelBtn);
    const outlineSection = section('Outline & beats', outlineActions, this.statusEl, this.rippleNotesEl, this.outlineList);
    const continuitySection = section('Continuity notes', this.notesInput, this.checkBtn);

    this.briefCol.append(briefSection, ideaSection, aiSection);
    this.outlineCol.append(outlineSection, continuitySection);
    this._syncBackendUI();
  }

  _wrap(label, control) {
    const wrap = el('label', 'h3sd-field');
    wrap.append(el('span', 'h3sd-label', label), control);
    return wrap;
  }

  mount(parent) {
    if (parent && this.root.parentNode !== parent) parent.append(this.root);
    return this.root;
  }

  setExpanded(expanded) {
    this.expanded = !!expanded;
    this.root.classList.toggle('is-expanded', this.expanded);
  }

  resetBackendSelection() {
    this._userToggledBackend = null;
  }

  _syncCancelVisibility() {
    const active = Boolean(this._busy || this._ctx?.host?.storyJob || this._ctx?.host?.checkJob);
    this.cancelBtn.hidden = !active;
  }

  setStatus(msg) {
    setText(this.statusEl, msg || '');
    this._syncCancelVisibility();
    this._ctx.onStatus?.(msg || '');
  }

  _setBackend(kind) {
    const next = kind === 'http' ? 'http' : 'comfy_node';
    const changed = this._backend !== next;
    this._userToggledBackend = next;
    this._backend = next;
    this._syncBackendUI();
    if (next === 'http' && !this.urlInput.value.trim()) {
      setText(this.backendNote, 'API endpoint selected — enter URL and model, then click Save AI settings.');
    } else if (next === 'comfy_node') {
      setText(this.backendNote, 'Active backend: ComfyUI Generate Text node');
    }
    if (changed && this._ctx.host?.storyClient?.saveSettings) {
      this._saveAiSettings({fromToggle: true});
    }
  }

  _syncBackendUI() {
    this.comfyBtn.setAttribute('aria-pressed', String(this._backend === 'comfy_node'));
    this.apiBtn.setAttribute('aria-pressed', String(this._backend === 'http'));
    this.clipHint.hidden = this._backend !== 'comfy_node';
    this.apiFields.hidden = this._backend !== 'http';
  }

  _hostFromUrl(rawUrl) {
    const cleaned = String(rawUrl ?? '').trim();
    if (!cleaned) return '';
    try {
      const parsed = new URL(cleaned);
      if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return '';
      return parsed.host.toLowerCase();
    } catch {
      return '';
    }
  }

  _syncKeyStatus() {
    const typedHost = this._hostFromUrl(this.urlInput.value);
    const activeHost = typedHost || this._settingsHost || '';
    const hasKey = Boolean(
      (activeHost && this._savedHosts.includes(activeHost))
      || (this._settingsHasKey && (!typedHost || typedHost === this._settingsHost)),
    );
    if (hasKey && activeHost) {
      setText(this.keyStatus, `Key saved for ${activeHost}`);
    } else if (hasKey) {
      setText(this.keyStatus, 'API key saved');
    } else if (this._savedHosts.length) {
      setText(this.keyStatus, `No API key saved for this host (saved: ${this._savedHosts.join(', ')})`);
    } else {
      setText(this.keyStatus, 'No API key saved');
    }
    this.forgetKeyBtn.hidden = !hasKey;
  }

  applySettings(res) {
    if (!res?.settings) return;
    const s = res.settings;
    const preferred = s.preferred_backend === 'http' || s.preferred_backend === 'comfy_node' ? s.preferred_backend : null;
    const active = res.active_backend === 'http' || res.active_backend === 'comfy_node' ? res.active_backend : null;
    const chosen = this._userToggledBackend ?? preferred ?? active ?? 'comfy_node';
    this._backend = chosen === 'http' ? 'http' : 'comfy_node';
    if (document.activeElement !== this.urlInput) this.urlInput.value = s.base_url || '';
    if (document.activeElement !== this.modelInput) this.modelInput.value = s.model || '';
    const pictures = s.pictures ?? s.send_pictures;
    this.picturesInput.checked = pictures !== false;
    const thinking = s.thinking;
    this.thinkingInput.checked = thinking === true || (
      typeof thinking === 'string' && !['', 'off', 'none', 'false'].includes(thinking.trim().toLowerCase())
    );
    this._savedHosts = Array.isArray(res.hosts) ? [...res.hosts] : [];
    this._settingsHost = typeof res.host === 'string' && res.host ? res.host : this._hostFromUrl(s.base_url);
    this._settingsHasKey = Boolean(res.has_key);
    this._syncKeyStatus();
    if (this._backend === 'http' && !this.urlInput.value.trim()) {
      setText(this.backendNote, 'API endpoint selected — enter URL and model, then click Save AI settings.');
    } else {
      const shown = this._userToggledBackend ?? active ?? this._backend;
      setText(this.backendNote, `Active backend: ${shown === 'comfy_node' ? 'ComfyUI Generate Text node' : 'HTTP API endpoint'}`);
    }
    this._syncBackendUI();
  }

  _typeStory(key, value) {
    const state = this._ctx?.editor?.state ?? this._state;
    if (!state) return;
    state.story ??= {title: '', premise: '', rules: '', format: '', template: '', idea_images: [], continuity_notes: ''};
    state.story[key] = value;
    this._ctx.editor?.typed?.();
  }

  _updateStory(key, value) {
    const state = this._ctx?.editor?.state ?? this._state;
    if (!state) return;
    state.story ??= {title: '', premise: '', rules: '', format: '', template: '', idea_images: [], continuity_notes: ''};
    state.story[key] = value;
    this._ctx.commit?.(false);
  }

  async _refreshAiSettings() {
    const host = this._ctx.host;
    if (!host?.storyClient?.loadSettings) return;
    const refreshed = await host.storyClient.loadSettings({
      project_id: host.projectStore?.projectId || undefined,
      timeline_id: host.node?.id != null ? String(host.node.id) : undefined,
    });
    if (refreshed?.settings) this.applySettings(refreshed);
  }

  async _saveAiSettings({fromToggle = false} = {}) {
    const client = this._ctx.host?.storyClient;
    if (!client) return;
    try {
      const saved = await client.saveSettings({
        preferred_backend: this._backend,
        base_url: this.urlInput.value.trim(),
        model: this.modelInput.value.trim(),
        pictures: !!this.picturesInput.checked,
        thinking: this.thinkingInput.checked ? 'on' : 'off',
      });
      if (this.keyInput.value.trim() && this.urlInput.value.trim()) {
        const keyRes = await client.saveApiKey?.(this.urlInput.value.trim(), this.keyInput.value.trim());
        this.keyInput.value = '';
        if (Array.isArray(keyRes?.hosts)) this._savedHosts = [...keyRes.hosts];
      }
      if (client.loadSettings) {
        await this._refreshAiSettings().catch(() => {
          if (saved?.settings) this.applySettings(saved);
        });
      } else if (saved?.settings) {
        this.applySettings(saved);
      } else {
        this._syncKeyStatus();
      }
      if (!fromToggle) {
        setText(this.backendNote, 'AI settings saved.');
      } else if (this._backend === 'http' && !this.urlInput.value.trim()) {
        setText(this.backendNote, 'API endpoint selected — enter URL and model, then click Save AI settings.');
      } else if (this._backend === 'comfy_node') {
        setText(this.backendNote, 'Active backend: ComfyUI Generate Text node');
      }
    } catch (err) {
      setText(this.backendNote, err.message);
    }
  }

  async _forgetApiKey() {
    const client = this._ctx.host?.storyClient;
    if (!client?.saveApiKey) return;
    const baseUrl = this.urlInput.value.trim() || (this._settingsHost ? `https://${this._settingsHost}` : '');
    if (!baseUrl) return;
    try {
      const res = await client.saveApiKey(baseUrl, '');
      const removedHost = this._hostFromUrl(baseUrl) || this._settingsHost;
      if (Array.isArray(res?.hosts)) this._savedHosts = [...res.hosts];
      else if (removedHost) this._savedHosts = this._savedHosts.filter((h) => h !== removedHost);
      this._settingsHasKey = false;
      this.keyInput.value = '';
      if (client.loadSettings) {
        await this._refreshAiSettings().catch(() => this._syncKeyStatus());
      } else {
        this._syncKeyStatus();
      }
      setText(this.backendNote, removedHost ? `Forgot API key for ${removedHost}.` : 'API key forgotten.');
    } catch (err) {
      setText(this.backendNote, err.message);
    }
  }

  _pickIdeaImage() {
    const editorHost = this._ctx.editor?.host;
    if (!editorHost?.uploadPicture || (this._ctx.editor?.readOnly?.length ?? 0) > 0) return;
    const picker = Object.assign(document.createElement('input'), {type: 'file', accept: 'image/*', multiple: true});
    picker.addEventListener('change', async () => {
      const files = [...(picker.files ?? [])];
      if (!files.length) return;
      const startProjectId = this._ctx.host?.projectStore?.projectId ?? null;
      let added = 0;
      try {
        for (const file of files) {
          const uploaded = await editorHost.uploadPicture(file);
          const currentProjectId = this._ctx.host?.projectStore?.projectId ?? null;
          if (startProjectId && currentProjectId && startProjectId !== currentProjectId) return;
          const liveState = this._ctx?.editor?.state ?? this._state;
          if (!liveState || !uploaded?.file) continue;
          liveState.story ??= {title: '', premise: '', rules: '', format: '', template: '', idea_images: [], continuity_notes: ''};
          liveState.story.idea_images ??= [];
          const fileObj = uploaded.file.file ?? uploaded.file;
          liveState.story.idea_images.push({file: fileObj});
          added += 1;
        }
        if (added > 0) {
          this._ctx.commit?.(false);
          this.render(this._ctx?.editor?.state ?? this._state, this._ctx);
        }
      } catch (err) {
        this.setStatus(err.message);
      }
    });
    picker.click();
  }

  async _runOutline() {
    const host = this._ctx.host;
    if (!host?.runStoryOutline || (this._ctx.editor?.readOnly?.length ?? 0) > 0) return;
    this._busy = true;
    this.setStatus('Generating story outline…');
    try {
      const totalSeconds = Math.max(0, Math.min(600, Number(this.secondsInput.value) || 0));
      await host.runStoryOutline({
        totalSeconds,
        onProgress: (v) => this.setStatus(v?.progress || 'Generating story outline…'),
      });
      this._busy = false;
      this.setStatus('Outline updated.');
      this._ctx.onAfterStory?.();
    } catch (err) {
      this._busy = false;
      this.setStatus(err.message);
    } finally {
      this._busy = false;
      this._syncCancelVisibility();
    }
  }

  async _runExpand(boxId, labelNum) {
    const host = this._ctx.host;
    if (!host?.runStoryExpand || !boxId || (this._ctx.editor?.readOnly?.length ?? 0) > 0) return;
    this._busy = true;
    this.setStatus(`Expanding clip ${labelNum}…`);
    try {
      await host.runStoryExpand(boxId, {
        onProgress: (v) => this.setStatus(v?.progress || `Expanding clip ${labelNum}…`),
      });
      this._busy = false;
      this.setStatus(`Clip ${labelNum} expanded.`);
      this._ctx.onAfterStory?.();
    } catch (err) {
      this._busy = false;
      this.setStatus(err.message);
    } finally {
      this._busy = false;
      this._syncCancelVisibility();
    }
  }

  showRippleResult(result, {boxId = null} = {}) {
    const updated = Array.isArray(result?.updated) ? result.updated.length : 0;
    const skipped = Array.isArray(result?.skipped) ? result.skipped : [];
    const failed = Array.isArray(result?.failed) ? result.failed : [];
    const notes = Array.isArray(result?.notes) ? result.notes.filter((n) => typeof n === 'string' && n.trim()) : [];
    const summary = skipped.length
      ? `Updated ${updated} downstream ${updated === 1 ? 'clip' : 'clips'}; skipped ${skipped.length} protected.`
      : failed.length
        ? `Updated ${updated} downstream ${updated === 1 ? 'clip' : 'clips'}; ${failed.length} failed.`
        : updated > 0
          ? `Updated ${updated} downstream ${updated === 1 ? 'clip' : 'clips'}.`
          : 'Downstream clips updated.';
    this.setStatus(summary);
    this.rippleNotesEl.replaceChildren();
    if (notes.length || skipped.length) {
      for (const note of notes) this.rippleNotesEl.append(el('p', 'h3cx-note', note));
      if (skipped.length && boxId) {
        this.rippleNotesEl.append(btn(
          'Include protected clips',
          'Also rewrite skipped hand-edited or already-rendered downstream clips',
          () => this._runRipple({boxId, includeProtected: true}),
        ));
      }
      this.rippleNotesEl.hidden = false;
    } else {
      this.rippleNotesEl.hidden = true;
    }
    return summary;
  }

  async _runRipple({boxId = null, includeProtected = false} = {}) {
    const host = this._ctx.host;
    const targetId = boxId ?? this._ctx.editor?.box?.()?.id ?? null;
    if ((this._ctx.editor?.readOnly?.length ?? 0) > 0) return;
    if (!host?.runStoryRipple || !targetId) {
      this.setStatus('Select a clip first.');
      return;
    }
    this._busy = true;
    this.rippleNotesEl.hidden = true;
    this.rippleNotesEl.replaceChildren();
    this.setStatus(includeProtected ? 'Updating downstream clips (including protected)…' : 'Updating downstream clips…');
    try {
      const result = await host.runStoryRipple(targetId, {
        includeProtected,
        onProgress: (v) => this.setStatus(v?.progress || 'Updating downstream clips…'),
      });
      this._busy = false;
      this.showRippleResult(result, {boxId: targetId});
      this._ctx.onAfterStory?.();
    } catch (err) {
      this._busy = false;
      this.setStatus(err.message);
    } finally {
      this._busy = false;
      this._syncCancelVisibility();
    }
  }

  async _runCheck() {
    const host = this._ctx.host;
    if (!host?.runCheck) return;
    this._busy = true;
    this.setStatus('Checking rendered clips…');
    try {
      await host.runCheck(null, (v) => this.setStatus(v?.progress || 'Checking clips…'));
      this._busy = false;
      this.setStatus('Continuity check finished.');
    } catch (err) {
      this._busy = false;
      this.setStatus(err.message);
    } finally {
      this._busy = false;
      this._syncCancelVisibility();
    }
  }

  render(state, ctx = {}) {
    this._state = state;
    this._ctx = ctx;
    const story = state?.story ?? {};
    const locked = (ctx.editor?.readOnly?.length ?? 0) > 0;
    this._syncCancelVisibility();

    for (const [key, input] of Object.entries(this.inputs)) {
      if (input) {
        input.disabled = locked;
        if (document.activeElement !== input) input.value = story[key] ?? '';
      }
    }
    this.formatCombo.setDisabled(locked);
    if (document.activeElement !== this.formatCombo.input) {
      this.formatCombo.setValue(story.format ?? '');
    }
    this.addIdeaBtn.disabled = locked;
    this.outlineBtn.disabled = locked;
    this.rippleBtn.disabled = locked;
    this.secondsInput.disabled = locked;

    // Mount template selector per host & project switch
    const projectKey = String(ctx.host?.projectStore?.projectId ?? ctx.host?.node?.id ?? '');
    if (ctx.host && ctx.host.storyClient?.getTemplates) {
      if (ctx.host !== this._templateHost || projectKey !== this._templateProjectKey) {
        this._templateHost = ctx.host;
        this._templateProjectKey = projectKey;
        const row = this._templateRowEl = templateRow({
          label: 'Saved template',
          value: story.template ?? '',
          disabled: locked,
          load: () => ctx.host.storyClient.getTemplates(),
        }, (val) => {
          this._updateStory('template', val);
        });
        this.templateSlot.replaceChildren(el('span', 'h3sd-label', 'Saved template'), row);
      } else {
        this._templateRowEl?.setValue?.(story.template ?? '');
        this._templateRowEl?.setDisabled?.(locked);
      }
    }

    // Idea images (unwrap canonical {file: {...}} and legacy/bare {filename, subfolder, type})
    this.ideaGrid.replaceChildren();
    const ideaImages = story.idea_images ?? [];
    for (let i = 0; i < ideaImages.length; i += 1) {
      const imgEntry = ideaImages[i];
      const imgFile = imgEntry?.file ?? imgEntry;
      const filename = String(imgFile?.filename || `Idea image ${i + 1}`);
      const item = el('div', 'h3sd-idea-item');
      const thumb = el('div', 'h3sd-idea-thumb');
      thumb.title = filename;
      const img = el('img');
      img.alt = filename;
      img.src = imgFile && typeof imgFile === 'object' ? (ctx.host?.viewUrl?.(imgFile) ?? '') : '';
      const del = decorateIcon(btn('', `Remove ${filename}`, () => {
        const liveState = this._ctx?.editor?.state ?? this._state;
        if (!liveState?.story?.idea_images || (this._ctx.editor?.readOnly?.length ?? 0) > 0) return;
        liveState.story.idea_images.splice(i, 1);
        this._ctx.commit?.(false);
        this.render(liveState, this._ctx);
      }), 'close', 'Remove idea image');
      del.disabled = locked;
      thumb.append(img, del);
      const nameEl = el('span', 'h3sd-idea-name', filename);
      nameEl.title = filename;
      item.append(thumb, nameEl);
      this.ideaGrid.append(item);
    }

    // Outline rows (preserve focused beat input while typing)
    if (document.activeElement && this.outlineList.contains(document.activeElement) && document.activeElement.tagName === 'TEXTAREA') {
      return;
    }
    const boxes = state?.boxes ?? [];
    this.outlineList.replaceChildren();
    if (!boxes.length) {
      this.outlineList.append(el('p', 'h3cx-note', 'No clips yet. Generate an outline or click + Clip in the Timeline.'));
      return;
    }
    boxes.forEach((box, index) => {
      const row = el('div', 'h3sd-beat-row');
      const head = el('div', 'h3sd-beat-head');
      const numBtn = el('button', 'h3sd-beat-num', `Clip ${index + 1} (${model.seconds(box.frames)}s)`);
      numBtn.type = 'button';
      numBtn.addEventListener('click', () => ctx.selectBox?.(box.id));
      head.append(numBtn);
      if (box.story_outdated) head.append(el('span', 'h3m-badge-warn', 'Story changed'));

      const controls = el('span', 'h3sd-beat-controls');
      const upBtn = decorateIcon(btn('', 'Move clip earlier', () => {
        if (locked || ctx.editor?.promptDraftsReady?.() === false) return;
        ctx.editor?.select(index);
        ctx.editor?.move(-1);
        this.render(this._ctx?.editor?.state ?? this._state, this._ctx);
      }), 'up', 'Move clip earlier');
      upBtn.disabled = locked || index === 0;
      const downBtn = decorateIcon(btn('', 'Move clip later', () => {
        if (locked || ctx.editor?.promptDraftsReady?.() === false) return;
        ctx.editor?.select(index);
        ctx.editor?.move(1);
        this.render(this._ctx?.editor?.state ?? this._state, this._ctx);
      }), 'down', 'Move clip later');
      downBtn.disabled = locked || index >= boxes.length - 1;
      const addAfterBtn = decorateIcon(btn('', 'Insert clip after', () => {
        const liveState = this._ctx?.editor?.state ?? this._state;
        if (!liveState || locked || this._ctx?.editor?.promptDraftsReady?.() === false) return;
        const context = this._ctx.editor?.host?.context?.() ?? 39;
        if (tracks.enabled(liveState) && this._ctx.editor?.trackEditor) {
          this._ctx.editor.trackEditor.mutate((st) => {
            const refBox = st.boxes[index];
            const trackId = refBox?.track ?? st.tracks?.find((t) => t.type === 'video')?.id ?? tracks.addTrack(st, 'video');
            const start = refBox ? (refBox.start ?? 0) + refBox.frames : tracks.durationFrames(st);
            const continues = !!refBox && !refBox.layers?.length;
            const frames = model.defaultFrames(!continues, context);
            const nextBox = {
              id: model.newId(st),
              track: trackId,
              start,
              frames,
              cut: !continues,
              memory: st.bible ? 'cast' : 'scene',
              prompt: '',
              seed: model.newSeed(),
              first: '',
              last: '',
            };
            for (const other of st.boxes) {
              if (other.track === trackId && other.start >= start) other.start += frames;
            }
            st.boxes.splice(index + 1, 0, nextBox);
            return nextBox.id;
          });
          this.render(this._ctx?.editor?.state ?? this._state, this._ctx);
          return;
        }
        const addedIdx = model.addBox(liveState, context);
        const added = liveState.boxes.splice(addedIdx, 1)[0];
        liveState.boxes.splice(index + 1, 0, added);
        this._ctx.editor?.select(index + 1);
        this._ctx.commit?.(true);
        this.render(this._ctx?.editor?.state ?? this._state, this._ctx);
      }), 'plus', 'Insert clip after');
      addAfterBtn.disabled = locked;
      const expandBtn = btn('Expand', `Expand beat into clip ${index + 1} prompt`, () => this._runExpand(box.id, index + 1));
      expandBtn.disabled = locked;
      const delBtn = decorateIcon(btn('', `Delete clip ${index + 1}`, () => {
        if (locked || ctx.editor?.promptDraftsReady?.() === false) return;
        ctx.editor?.select(index);
        ctx.editor?.remove();
        this.render(this._ctx?.editor?.state ?? this._state, this._ctx);
      }), 'close', `Delete clip ${index + 1}`);
      delBtn.disabled = locked;
      controls.append(upBtn, downBtn, addAfterBtn, expandBtn, delBtn);
      head.append(controls);

      const boxId = box.id;
      const beatInput = el('textarea', 'h3ct-text');
      beatInput.rows = 2;
      beatInput.disabled = locked;
      beatInput.placeholder = `Beat for clip ${index + 1}…`;
      beatInput.setAttribute('aria-label', `Outline beat for clip ${index + 1}`);
      beatInput.value = box.beat ?? '';
      beatInput.addEventListener('input', () => {
        const liveState = this._ctx?.editor?.state ?? this._state;
        const liveBox = liveState?.boxes?.find((b) => b.id === boxId);
        if (!liveBox) return;
        const next = beatInput.value;
        if ((liveBox.beat ?? '') === next) return;
        liveBox.beat = next;
        model.markDownstreamOutdated(liveState, boxId);
        this._ctx?.editor?.typed?.();
      });
      beatInput.addEventListener('change', () => {
        const liveState = this._ctx?.editor?.state ?? this._state;
        const liveBox = liveState?.boxes?.find((b) => b.id === boxId);
        if (!liveBox) return;
        const next = beatInput.value;
        const changed = (liveBox.beat ?? '') !== next;
        if (changed) {
          liveBox.beat = next;
          model.markDownstreamOutdated(liveState, boxId);
        }
        if (changed || this._ctx?.editor?.typingTimer != null) {
          this._ctx?.commit?.(false);
          this.render(this._ctx?.editor?.state ?? this._state, this._ctx);
        }
      });

      row.append(head, beatInput);
      this.outlineList.append(row);
    });
  }

  destroy() {
    this.formatCombo.destroy();
  }
}
