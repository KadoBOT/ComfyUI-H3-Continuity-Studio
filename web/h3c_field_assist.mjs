import {decorateIcon} from './h3c_icons.mjs?v=2123dfc8c97d';
import {setText} from './h3c_dom.mjs?v=584a9bf55653';
import {shotTiming} from './h3c_prompt_shots.mjs?v=21409e6830a3';
import {lookAt} from './h3c_timeline_model.mjs?v=377a04c22a76';

export const ACTIVE_ASSIST_MESSAGE = 'Finish, discard, or cancel the active AI suggestion first.';
export const LEAVE_ASSIST_MESSAGE = 'Accept, discard, or cancel the active AI suggestion before leaving this clip.';
export const DEFAULT_WRITING_STYLE = 'short';
export const WRITING_STYLES = Object.freeze([
  Object.freeze({value: 'short', label: 'Short'}),
  Object.freeze({value: 'detailed', label: 'Detailed'}),
  Object.freeze({value: 'elaborate', label: 'Elaborate'}),
]);
const WRITING_STYLE_VALUES = new Set(WRITING_STYLES.map((item) => item.value));
const STALE_WARNING = 'The clip prompt changed while generating. Copy this text or Discard and run again.';
const PLACEHOLDER_GENERATE = 'Optional direction (e.g. tense mood, handheld push-in)\u2026';
const PLACEHOLDER_ENHANCE = 'Optional direction (e.g. make tighter, more concrete)\u2026';
const PLACEHOLDER_FOLLOWUP = 'Optional refinement (e.g. shorter, emphasize rain)\u2026';

const el = (tag, cls, text) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
};

const btn = (text, action, extraCls = '') => {
  const node = el('button', extraCls ? `h3ct-button ${extraCls}` : 'h3ct-button', text);
  node.type = 'button';
  node.addEventListener('click', action);
  return node;
};

const triggerMeta = (label, nonEmpty) => ({
  icon: nonEmpty ? 'sparkles' : 'wand',
  aria: `${nonEmpty ? 'Enhance' : 'Generate'} ${label} with AI`,
});

const style = () => {
  if (document.getElementById('h3fa-style')) return;
  const node = el('style');
  node.id = 'h3fa-style';
  node.textContent = `
.h3fa-trigger{padding:2px 5px;min-height:22px;line-height:1;opacity:.85;flex:none}
.h3fa-trigger:hover,.h3fa-trigger[aria-expanded=true]{opacity:1;border-color:#5b8fe8}
.h3fa-trigger svg{width:14px;height:14px}
.h3fa-has-trigger{position:relative;min-width:0}
.h3fa-has-trigger>input,.h3fa-has-trigger>textarea,.h3fa-has-trigger>.h3cm-wrap>textarea{padding-right:32px}
.h3fa-has-trigger>.h3fa-trigger{position:absolute;top:4px;right:4px;z-index:2;width:24px;height:24px;padding:3px!important;display:inline-flex;align-items:center;justify-content:center;border-radius:4px;opacity:.78;background:rgba(24,28,36,.75)}
.h3fa-has-trigger:not(.h3fa-has-trigger-area)>.h3fa-trigger{top:50%;transform:translateY(-50%)}
.h3fa-has-trigger>.h3fa-trigger:hover,.h3fa-has-trigger>.h3fa-trigger:focus-visible,.h3fa-has-trigger>.h3fa-trigger[aria-expanded=true]{opacity:1;border-color:#5b8fe8;background:#242c3a}
.h3fa-bar{display:flex;flex-direction:column;gap:6px;margin-top:4px;padding:8px 10px;border:1px solid #3c485c;border-radius:6px;background:#1b2029}
.h3fa-row{display:flex;flex-wrap:wrap;align-items:center;gap:6px}
.h3fa-input{flex:1 1 180px}
.h3fa-bar select.h3fa-style{flex:0 0 auto;width:auto}
.h3fa-proposal{width:100%;min-width:0;resize:vertical}
.h3fa-status{margin:0;font-size:12px;color:var(--h3b-muted,#aab2bf)}
.h3fa-error{margin:0;font-size:12px}
`;
  document.head.append(node);
};

export class FieldAssistController {
  constructor(panel) {
    style();
    this.panel = panel;
    this.session = null;
    this.fields = new Map();
    this.bar = null;
    this.requestSeq = 0;
    this._observers = [];
    this.selectedStyle = DEFAULT_WRITING_STYLE;
  }

  _disconnectObservers() {
    for (const obs of this._observers) obs.disconnect();
    this._observers = [];
  }

  _styleSelect(entry) {
    const select = el('select', 'h3ct-select h3fa-style');
    select.setAttribute('aria-label', `Writing style for ${entry.meta.label}`);
    for (const item of WRITING_STYLES) {
      const opt = el('option', null, item.label);
      opt.value = item.value;
      select.append(opt);
    }
    select.value = this.selectedStyle;
    select.addEventListener('change', () => {
      if (WRITING_STYLE_VALUES.has(select.value)) this.selectedStyle = select.value;
    });
    return select;
  }

  canAssist() {
    const editor = this.panel.editor;
    return Boolean(editor.host?.hasTextAi?.() && !editor.readOnly?.length);
  }

  beginRender(videoId) {
    this._disconnectObservers();
    this.syncVideo(videoId);
    if (this.session && !this.canAssist()) this.reset();
    this.fields.clear();
    this.bar = null;
  }

  endRender() {
    if (this.session && !this.fields.has(this.session.fieldId)) {
      this.reset();
    }
  }

  syncVideo(videoId) {
    if (this.session && this.session.videoId !== videoId) {
      this.reset();
    }
  }

  blocksLeave() {
    return Boolean(this.session && (this.session.state === 'running' || this.session.state === 'preview'));
  }

  closeTransient() {
    if (this.session && (this.session.state === 'compose' || this.session.state === 'error')) {
      this._clearSession({restoreFocus: false});
    }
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
    this._disconnectObservers();
    this.reset();
    this.fields.clear();
  }

  attach(wrap, labelRow, input, meta, inputWrap = null) {
    if (!meta || !this.canAssist()) return null;
    const trigger = el('button', 'h3ct-button h3fa-trigger');
    trigger.type = 'button';
    let lastNonEmpty = input.value.trim() !== '';
    const applyIcon = (nonEmpty) => {
      const {icon: name, aria} = triggerMeta(meta.label, nonEmpty);
      decorateIcon(trigger, name, aria);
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
          if (entry.composeInput) entry.composeInput.placeholder = nonEmpty ? PLACEHOLDER_ENHANCE : PLACEHOLDER_GENERATE;
        }
      },
    };
    this.fields.set(meta.id, entry);

    const isArea = input.tagName === 'TEXTAREA';
    const syncScrollbar = () => {
      if (!inputWrap || !isArea) return;
      const offsetW = Number(input.offsetWidth || 0);
      const clientW = Number(input.clientWidth || 0);
      const sb = offsetW > 0 && clientW > 0 ? Math.max(0, offsetW - clientW - 2) : 0;
      trigger.style.right = sb > 0 ? `${4 + sb}px` : '';
    };

    input.addEventListener('input', () => {
      entry.syncIcon();
      syncScrollbar();
    });
    trigger.addEventListener('click', (event) => {
      event.preventDefault();
      event.stopPropagation();
      this._onTriggerClick(entry);
    });

    if (inputWrap) {
      inputWrap.classList.add('h3fa-has-trigger');
      if (isArea) inputWrap.classList.add('h3fa-has-trigger-area');
      inputWrap.append(trigger);
      if (isArea) {
        syncScrollbar();
        if (typeof ResizeObserver === 'function') {
          const obs = new ResizeObserver(syncScrollbar);
          obs.observe(input);
          this._observers.push(obs);
        }
      }
    } else {
      labelRow.append(trigger);
    }

    if (isActive) {
      if (this.session.state === 'preview' && this.panel.editor.video?.()?.prompt !== this.session.expectedSource) {
        this.session.stale = true;
      }
      this._mountBar(entry, {focus: false});
    }
    return trigger;
  }

  buildContext(meta) {
    const editor = this.panel.editor;
    const state = editor.state;
    const selected = editor.selected;
    const box = editor.box?.();
    const video = editor.video?.();
    const contextFrames = editor.host?.context?.() ?? 39;
    const layerId = editor.pickedLayer?.()?.id ?? null;
    const timing = shotTiming(state, selected, contextFrames, layerId);

    const ctx = {
      prompt: video?.prompt ?? '',
      shared_prompt: state?.prompt ?? '',
      clip_duration: timing.duration,
      carry_frames: timing.carry,
    };

    if (meta.shotNumber != null) {
      const idx = timing.shots.findIndex((s) => s.number === meta.shotNumber);
      if (idx >= 0) {
        const shot = timing.shots[idx];
        const nextShot = timing.shots[idx + 1] ?? null;
        let duration = null;
        if (shot.seconds != null) {
          const end = nextShot?.seconds != null ? nextShot.seconds : timing.duration;
          duration = Math.max(0, Math.round((end - shot.seconds) * 1000) / 1000);
        }
        ctx.shot_timing = {
          number: shot.number,
          seconds: shot.seconds,
          duration,
          ...(shot.cut != null ? {cut: shot.cut} : {}),
        };
      }
    }

    const entities = Array.isArray(state?.bible?.entities) ? state.bible.entities : [];
    if (entities.length && box) {
      const byId = new Map(entities.filter((e) => e && typeof e === 'object').map((e) => [e.id, e]));
      const castList = [];
      const seenIds = new Set();
      const addEntity = (entity, label = '') => {
        const lookIdx = lookAt(entity, state.boxes, selected);
        const look = lookIdx > 0 ? (entity.looks?.[lookIdx - 1]?.description ?? '') : '';
        castList.push({
          label,
          name: entity.name ?? '',
          kind: entity.kind ?? '',
          description: entity.description ?? '',
          look,
        });
      };
      if (box.cast && typeof box.cast === 'object') {
        for (const [label, entityId] of Object.entries(box.cast)) {
          const entity = byId.get(entityId);
          if (!entity) continue;
          seenIds.add(entity.id);
          addEntity(entity, label);
        }
      }
      const schedIds = [
        ...(Array.isArray(box.schedule?.entities) ? box.schedule.entities : []),
        ...(typeof box.schedule?.place === 'string' ? [box.schedule.place] : []),
      ];
      for (const entityId of schedIds) {
        if (seenIds.has(entityId)) continue;
        const entity = byId.get(entityId);
        if (!entity) continue;
        seenIds.add(entity.id);
        addEntity(entity, '');
      }
      if (castList.length) ctx.cast = castList;
    }

    if (meta.dialogueMeta) {
      const dm = typeof meta.dialogueMeta === 'function' ? meta.dialogueMeta() : meta.dialogueMeta;
      if (dm) ctx.dialogue_meta = dm;
    }
    return ctx;
  }

  _onTriggerClick(entry) {
    if (!this.canAssist()) return;
    if (this.session) {
      if (this.session.fieldId === entry.meta.id) {
        if (this.session.state === 'compose' || this.session.state === 'error') {
          this._clearSession({restoreFocus: true});
        }
        return;
      }
      if (this.session.state === 'compose' || this.session.state === 'error') {
        this._clearSession({restoreFocus: false});
      } else {
        this.panel.draftMessage?.(ACTIVE_ASSIST_MESSAGE);
        return;
      }
    }
    const video = this.panel.editor.video?.();
    if (!video) return;
    const box = this.panel.editor.box?.();
    this.session = {
      fieldId: entry.meta.id,
      videoId: video.id,
      boxId: box?.id ?? video.id,
      fieldKey: entry.meta.fieldKey,
      label: entry.meta.label,
      state: 'compose',
      expectedSource: null,
      originalValue: entry.input.value,
      initialMode: entry.input.value.trim() ? 'enhance' : 'generate',
      initialFeedback: '',
      feedback: '',
      followUp: '',
      proposal: '',
      hasProposal: false,
      attempt: 0,
      runningKind: null,
      error: '',
      stale: false,
      requestSeq: 0,
      controller: null,
    };
    entry.button.setAttribute('aria-expanded', 'true');
    this._mountBar(entry, {focus: true});
  }

  _syncDiscardButton() {
    if (this.panel.discardButton) {
      this.panel.discardButton.hidden = !this.panel.hasDrafts();
    }
  }

  _clearAssistNotice() {
    if (this.panel.message === ACTIVE_ASSIST_MESSAGE || this.panel.message === LEAVE_ASSIST_MESSAGE) {
      this.panel.draftMessage?.('');
    }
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
    this._clearAssistNotice();
    this._syncDiscardButton();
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

    const handleEscape = (event) => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      event.stopPropagation();
      if (session.state === 'running') {
        this._cancelRunning(entry);
      } else {
        this._clearSession({restoreFocus: true});
      }
    };
    bar.addEventListener('keydown', handleEscape);

    let focusTarget = null;

    if (session.state === 'compose') {
      const nonEmpty = entry.input.value.trim() !== '';
      const steer = el('input', 'h3ct-text h3fa-input');
      steer.type = 'text';
      steer.value = session.feedback;
      steer.placeholder = nonEmpty ? PLACEHOLDER_ENHANCE : PLACEHOLDER_GENERATE;
      steer.setAttribute('aria-label', `Steering feedback for ${entry.meta.label}`);
      steer.addEventListener('input', () => { session.feedback = steer.value; });
      steer.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') {
          event.preventDefault();
          event.stopPropagation();
          this._submitCompose(entry);
        }
      });

      const submitBtn = btn(nonEmpty ? 'Enhance' : 'Generate', () => this._submitCompose(entry), 'h3ct-primary');
      const cancelBtn = btn('Cancel', () => this._clearSession({restoreFocus: true}));
      entry.composeSubmit = submitBtn;
      entry.composeInput = steer;

      const row = el('div', 'h3fa-row');
      row.append(steer, this._styleSelect(entry), submitBtn, cancelBtn);
      bar.append(row);
      focusTarget = steer;
    } else if (session.state === 'running') {
      const verb = session.runningKind === 'refine' ? 'Refining'
        : session.runningKind === 'enhance' ? 'Enhancing' : 'Generating';
      const status = el('p', 'h3fa-status', `${verb} ${entry.meta.label}\u2026`);
      status.setAttribute('role', 'status');
      status.setAttribute('aria-live', 'polite');
      const cancelBtn = btn('Cancel', () => this._cancelRunning(entry));
      const row = el('div', 'h3fa-row');
      row.append(status, cancelBtn);
      bar.append(row);
      focusTarget = cancelBtn;
    } else if (session.state === 'preview') {
      if (session.stale) {
        const warn = el('p', 'h3pf-error h3fa-error', STALE_WARNING);
        warn.setAttribute('role', 'status');
        warn.setAttribute('aria-live', 'polite');
        bar.append(warn);
      }
      if (session.error) {
        const err = el('p', 'h3pf-error h3fa-error', session.error);
        err.setAttribute('role', 'status');
        err.setAttribute('aria-live', 'polite');
        bar.append(err);
      }

      const area = el('textarea', 'h3ct-text h3fa-proposal');
      area.rows = entry.meta.suggestions?.length ? 2 : 4;
      area.value = session.proposal;
      area.setAttribute('aria-label', `Proposed ${entry.meta.label}`);

      const followUp = el('input', 'h3ct-text h3fa-input');
      followUp.type = 'text';
      followUp.value = session.followUp;
      followUp.placeholder = PLACEHOLDER_FOLLOWUP;
      followUp.setAttribute('aria-label', `Follow-up feedback for ${entry.meta.label}`);

      const acceptBtn = btn('Accept', () => this._accept(entry), 'h3ct-primary');
      acceptBtn.disabled = Boolean(session.stale || this.panel.editor.readOnly?.length);

      const refineBtn = btn('Refine', () => this._submitRefine(entry));
      const syncRefine = () => {
        refineBtn.disabled = !session.followUp.trim() || !session.proposal.trim();
      };
      syncRefine();

      area.addEventListener('input', () => {
        session.proposal = area.value;
        syncRefine();
      });
      followUp.addEventListener('input', () => {
        session.followUp = followUp.value;
        syncRefine();
      });
      followUp.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') {
          event.preventDefault();
          event.stopPropagation();
          if (!refineBtn.disabled) this._submitRefine(entry);
        }
      });

      const tryAgainBtn = btn('Try again', () => this._submitTryAgain(entry));
      const discardBtn = btn('Discard', () => this._clearSession({restoreFocus: true}));

      const followRow = el('div', 'h3fa-row');
      followRow.append(followUp, this._styleSelect(entry));
      const actions = el('div', 'h3fa-row');
      actions.append(acceptBtn, refineBtn, tryAgainBtn, discardBtn);
      bar.append(area, followRow, actions);
      focusTarget = area;
    } else if (session.state === 'error') {
      const err = el('p', 'h3pf-error h3fa-error', session.error);
      err.setAttribute('role', 'status');
      err.setAttribute('aria-live', 'polite');
      const retryBtn = btn('Retry', () => this._submitRetry(entry), 'h3ct-primary');
      const cancelBtn = btn('Cancel', () => this._clearSession({restoreFocus: true}));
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
    const editor = this.panel.editor;
    const video = editor.video?.();
    if (!video) return;

    session.boxId = editor.box?.()?.id ?? video.id;
    session.videoId = video.id;
    session.expectedSource = video.prompt;
    session.originalValue = entry.input.value;
    session.initialMode = session.originalValue.trim() ? 'enhance' : 'generate';
    session.initialFeedback = session.feedback.trim();
    session.attempt = 0;
    session.error = '';
    session.stale = false;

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
    const current = this.fields.get(session.fieldId) ?? entry;
    this._clearAssistNotice();
    this._syncDiscardButton();
    if (current) this._mountBar(current, {focus: true});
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

    this._syncDiscardButton();
    this._mountBar(entry, {focus: false});

    const itemLabel = typeof entry.meta.itemLabel === 'function'
      ? entry.meta.itemLabel()
      : (entry.meta.itemLabel ?? '');

    const payload = {
      field_key: entry.meta.fieldKey,
      mode,
      style: this.selectedStyle,
      current_value: mode === 'enhance' ? currentValue : '',
      feedback,
      attempt,
      shot_number: entry.meta.shotNumber ?? null,
      item_index: entry.meta.itemIndex ?? null,
      item_label: itemLabel,
      context: this.buildContext(entry.meta),
    };

    try {
      const res = await this.panel.editor.host.assistPromptField(payload, {signal: controller.signal});
      if (this.session !== session || session.requestSeq !== seq || controller.signal.aborted) return;
      const video = this.panel.editor.video?.();
      if (!video || video.id !== session.videoId) {
        this.reset();
        return;
      }
      const text = typeof res?.text === 'string' ? res.text : '';
      if (!text.trim()) throw new Error('The AI returned an empty suggestion. Try again.');

      session.controller = null;
      session.runningKind = null;
      session.proposal = text;
      session.hasProposal = true;
      session.followUp = '';
      session.error = '';
      session.stale = video.prompt !== session.expectedSource;
      session.state = 'preview';

      this._syncDiscardButton();
      const liveEntry = this.fields.get(session.fieldId) ?? entry;
      if (liveEntry) this._mountBar(liveEntry, {focus: true});
    } catch (err) {
      if (this.session !== session || session.requestSeq !== seq) return;
      session.controller = null;
      session.runningKind = null;
      if (controller.signal.aborted || err?.name === 'AbortError') {
        session.state = session.hasProposal ? 'preview' : 'compose';
        this._syncDiscardButton();
        const liveEntry = this.fields.get(session.fieldId) ?? entry;
        if (liveEntry) this._mountBar(liveEntry, {focus: true});
        return;
      }
      const video = this.panel.editor.video?.();
      if (!video || video.id !== session.videoId) {
        this.reset();
        return;
      }
      const message = String(err?.message || err || 'Could not generate suggestion.');
      session.error = message;
      if (session.hasProposal) {
        session.stale = video.prompt !== session.expectedSource;
        session.state = 'preview';
      } else {
        session.state = 'error';
      }
      this._syncDiscardButton();
      const liveEntry = this.fields.get(session.fieldId) ?? entry;
      if (liveEntry) this._mountBar(liveEntry, {focus: true});
    }
  }

  _accept(entry) {
    const session = this.session;
    if (!session || session.fieldId !== entry.meta.id || session.state !== 'preview') return;
    const editor = this.panel.editor;
    const video = editor.video?.();
    if (!video || video.id !== session.videoId) {
      this.reset();
      return;
    }
    if (video.prompt !== session.expectedSource || editor.readOnly?.length) {
      session.stale = true;
      const liveEntry = this.fields.get(session.fieldId) ?? entry;
      if (liveEntry) this._mountBar(liveEntry, {focus: false});
      return;
    }

    const accepted = session.proposal;
    const fieldId = session.fieldId;
    const fieldLabel = session.label;
    const liveEntry = this.fields.get(fieldId) ?? entry;

    this.session = null;
    this._removeBar();
    this._clearAssistNotice();
    if (liveEntry) {
      liveEntry.button.setAttribute('aria-expanded', 'false');
      liveEntry.button.disabled = false;
    }

    editor.flushTyping?.();
    if (liveEntry) {
      liveEntry.input.value = accepted;
      liveEntry.syncIcon();
    }
    liveEntry.meta.onAccept(accepted);
    this._syncDiscardButton();

    const target = this.fields.get(fieldId)?.input ?? this.panel.controls.get(fieldLabel);
    target?.focus?.();
  }
}
