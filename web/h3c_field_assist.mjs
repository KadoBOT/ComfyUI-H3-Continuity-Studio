import {decorateIcon} from './h3c_icons.mjs?v=614983894ecd';
import {setText} from './h3c_dom.mjs?v=59dbfd6fe908';
import {shotTiming} from './h3c_prompt_shots.mjs?v=abe0757f0ca0';
import {lookAt} from './h3c_timeline_model.mjs?v=8d1c68c06a4e';
import * as tracks from './h3c_tracks.mjs?v=b260649e5924';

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
.h3fa-block-preview{display:flex;flex-direction:column;gap:8px;max-height:320px;overflow:auto;padding-right:2px}
.h3fa-block-item{display:flex;flex-direction:column;gap:4px;padding:6px 8px;border:1px solid #2e3748;border-radius:5px;background:rgba(0,0,0,.18)}
.h3fa-block-item-head{display:flex;align-items:center;gap:6px;flex-wrap:wrap;font-size:12px}
.h3fa-block-item-label{color:#d7dde8;font-weight:500;margin-right:auto}
.h3fa-badge{font-size:10px;line-height:1.2;padding:1px 6px;border-radius:9px;font-weight:600;text-transform:uppercase;letter-spacing:.03em}
.h3fa-badge-new{background:rgba(102,188,144,.18);color:#8be0b2;border:1px solid rgba(102,188,144,.4)}
.h3fa-badge-updated{background:rgba(122,162,247,.18);color:#a4c2ff;border:1px solid rgba(122,162,247,.4)}
.h3fa-badge-cleared{background:rgba(240,180,90,.16);color:#f3c37a;border:1px solid rgba(240,180,90,.4)}
.h3fa-cleared-val{font-size:12px;color:#8e97a8;text-decoration:line-through;white-space:pre-wrap;overflow-wrap:anywhere}
.h3fa-kept-note{font-style:italic}
`;
  document.head.append(node);
};

export class FieldAssistController {
  constructor(panel) {
    style();
    this.panel = panel;
    this.session = null;
    this.fields = new Map();
    this.blocks = new Map();
    this.bar = null;
    this.requestSeq = 0;
    this._observers = new Set();
    this._fieldSlots = new WeakMap();
    this._blockSlots = new WeakMap();
    this._scrollbarPending = new Set();
    this._scrollbarRaf = 0;
    this.selectedStyle = DEFAULT_WRITING_STYLE;
  }

  disconnectObservers() {
    if (this._scrollbarRaf && typeof globalThis.cancelAnimationFrame === 'function') {
      globalThis.cancelAnimationFrame(this._scrollbarRaf);
    }
    this._scrollbarRaf = 0;
    this._scrollbarPending.clear();
    for (const obs of this._observers) obs.disconnect();
    this._observers.clear();
  }

  _disconnectObservers() {
    this.disconnectObservers();
  }

  _scheduleScrollbar(state) {
    if (!state?.inputWrap || !state.isArea) return;
    this._scrollbarPending.add(state);
    if (this._scrollbarRaf) return;
    if (typeof globalThis.requestAnimationFrame === 'function') {
      this._scrollbarRaf = globalThis.requestAnimationFrame(() => this._flushScrollbars());
    } else {
      this._flushScrollbars();
    }
  }

  _flushScrollbars() {
    this._scrollbarRaf = 0;
    if (!this._scrollbarPending.size) return;
    const states = [...this._scrollbarPending];
    this._scrollbarPending.clear();
    const widths = [];
    for (const state of states) {
      if (!state.input?.isConnected || state.trigger.hidden) {
        widths.push(null);
        continue;
      }
      const offsetW = Number(state.input.offsetWidth || 0);
      const clientW = Number(state.input.clientWidth || 0);
      widths.push(offsetW > 0 && clientW > 0 ? Math.max(0, offsetW - clientW - 2) : 0);
    }
    for (let i = 0; i < states.length; i++) {
      const sb = widths[i];
      if (sb === null) continue;
      const nextRight = sb > 0 ? `${4 + sb}px` : '';
      if (states[i].trigger.style.right !== nextRight) {
        states[i].trigger.style.right = nextRight;
      }
    }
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

  _videoSignature(video) {
    if (!video) return '';
    return video.prompt_spec && typeof video.prompt_spec === 'object'
      ? JSON.stringify(video.prompt_spec)
      : String(video.prompt ?? '');
  }

  canAssist() {
    const editor = this.panel.editor;
    return Boolean(editor.host?.hasTextAi?.() && !editor.readOnly?.length);
  }

  beginRender(videoId) {
    this.syncVideo(videoId);
    if (this.session && !this.canAssist()) this.reset();
    this.fields.clear();
    this.blocks.clear();
    if (!this.session) this._removeBar();
  }

  endRender() {
    if (!this.session) return;
    const alive = this.session.kind === 'block'
      ? this.blocks.has(this.session.blockId)
      : this.fields.has(this.session.fieldId);
    if (!alive) this.reset();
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
    this.disconnectObservers();
    this.reset();
    this.fields.clear();
    this.blocks.clear();
  }

  detach(input) {
    const state = input ? this._fieldSlots.get(input) : null;
    if (!state) return;
    state.trigger.hidden = true;
    state.trigger.setAttribute('aria-expanded', 'false');
    state.trigger.disabled = false;
    if (state.inputWrap) {
      state.inputWrap.classList.remove('h3fa-has-trigger', 'h3fa-has-trigger-area');
    }
  }

  detachBlock(anchor) {
    const state = anchor ? this._blockSlots.get(anchor) : null;
    if (!state) return;
    state.trigger.hidden = true;
    state.trigger.setAttribute('aria-expanded', 'false');
    state.trigger.disabled = false;
  }

  attach(wrap, labelRow, input, meta, inputWrap = null) {
    if (!meta || !this.canAssist()) {
      this.detach(input);
      return null;
    }
    const isArea = input.tagName === 'TEXTAREA';
    let state = this._fieldSlots.get(input);
    const nonEmpty = input.value.trim() !== '';

    if (!state) {
      const trigger = el('button', 'h3ct-button h3fa-trigger');
      trigger.type = 'button';
      const entry = {
        wrap,
        input,
        button: trigger,
        meta,
        composeSubmit: null,
        composeInput: null,
        syncIcon: () => {
          const curNonEmpty = input.value.trim() !== '';
          const curLabel = entry.meta.label;
          if (curNonEmpty !== state.lastNonEmpty || curLabel !== state.lastLabel) {
            state.lastNonEmpty = curNonEmpty;
            state.lastLabel = curLabel;
            const {icon: name, aria} = triggerMeta(curLabel, curNonEmpty);
            decorateIcon(trigger, name, aria);
          }
          if (this.session?.kind !== 'block' && this.session?.fieldId === entry.meta.id && this.session.state === 'compose') {
            if (entry.composeSubmit) setText(entry.composeSubmit, curNonEmpty ? 'Enhance' : 'Generate');
            if (entry.composeInput) entry.composeInput.placeholder = curNonEmpty ? PLACEHOLDER_ENHANCE : PLACEHOLDER_GENERATE;
          }
        },
      };
      state = {
        trigger,
        entry,
        input,
        inputWrap,
        labelRow,
        isArea,
        lastNonEmpty: null,
        lastLabel: null,
        observer: null,
      };
      this._fieldSlots.set(input, state);

      input.addEventListener('input', () => {
        if (state.trigger.hidden) return;
        entry.syncIcon();
        this._scheduleScrollbar(state);
        this.syncBlockIcons();
      });
      trigger.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        this._onTriggerClick(entry);
      });

      if (inputWrap && isArea && typeof ResizeObserver === 'function') {
        const obs = new ResizeObserver(() => this._scheduleScrollbar(state));
        obs.observe(input);
        state.observer = obs;
        this._observers.add(obs);
      }
    } else {
      state.entry.wrap = wrap;
      state.entry.meta = meta;
      state.entry.composeSubmit = null;
      state.entry.composeInput = null;
      state.inputWrap = inputWrap;
      state.labelRow = labelRow;
      if (inputWrap && isArea && !state.observer && typeof ResizeObserver === 'function') {
        const obs = new ResizeObserver(() => this._scheduleScrollbar(state));
        obs.observe(input);
        state.observer = obs;
        this._observers.add(obs);
      }
    }

    const {trigger, entry} = state;
    trigger.hidden = false;
    if (nonEmpty !== state.lastNonEmpty || meta.label !== state.lastLabel) {
      state.lastNonEmpty = nonEmpty;
      state.lastLabel = meta.label;
      const {icon: name, aria} = triggerMeta(meta.label, nonEmpty);
      decorateIcon(trigger, name, aria);
    }

    const isActive = this.session?.kind !== 'block' && this.session?.fieldId === meta.id;
    const expandedStr = String(isActive);
    if (trigger.getAttribute('aria-expanded') !== expandedStr) {
      trigger.setAttribute('aria-expanded', expandedStr);
    }
    trigger.disabled = Boolean(isActive && this.session.state === 'running');

    this.fields.set(meta.id, entry);

    if (inputWrap) {
      inputWrap.classList.add('h3fa-has-trigger');
      if (isArea) inputWrap.classList.add('h3fa-has-trigger-area');
      if (trigger.parentNode !== inputWrap) inputWrap.append(trigger);
      if (isArea) this._scheduleScrollbar(state);
    } else if (trigger.parentNode !== labelRow) {
      labelRow.append(trigger);
    }

    if (isActive) {
      if (this.session.state === 'preview' && this._videoSignature(this.panel.editor.video?.()) !== this.session.expectedSource) {
        this.session.stale = true;
      }
      this._mountBar(entry, {focus: false});
    }
    return trigger;
  }

  syncBlockIcons() {
    for (const block of this.blocks.values()) block.syncIcon();
  }

  attachBlock(container, anchor, meta) {
    if (!meta || !Array.isArray(meta.fields) || !meta.fields.length || !this.canAssist()) {
      this.detachBlock(anchor);
      return null;
    }
    const hasContent = (m) => m.fields.some((f) => String(f.getValue?.() ?? '').trim() !== '');
    let state = this._blockSlots.get(anchor);
    const nonEmpty = hasContent(meta);

    if (!state) {
      const trigger = el('button', 'h3ct-button h3fa-trigger');
      trigger.type = 'button';
      const entry = {
        container,
        anchor,
        button: trigger,
        meta,
        composeSubmit: null,
        composeInput: null,
        syncIcon: () => {
          const curNonEmpty = hasContent(entry.meta);
          const curLabel = entry.meta.label;
          if (curNonEmpty !== state.lastNonEmpty || curLabel !== state.lastLabel) {
            state.lastNonEmpty = curNonEmpty;
            state.lastLabel = curLabel;
            const {icon: name, aria} = triggerMeta(curLabel, curNonEmpty);
            decorateIcon(trigger, name, aria);
          }
          if (this.session?.kind === 'block' && this.session.blockId === entry.meta.id && this.session.state === 'compose') {
            if (entry.composeSubmit) setText(entry.composeSubmit, curNonEmpty ? 'Enhance' : 'Generate');
            if (entry.composeInput) entry.composeInput.placeholder = curNonEmpty ? PLACEHOLDER_ENHANCE : PLACEHOLDER_GENERATE;
          }
        },
      };
      state = {
        trigger,
        entry,
        lastNonEmpty: null,
        lastLabel: null,
      };
      this._blockSlots.set(anchor, state);

      trigger.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        this._onBlockTriggerClick(entry);
      });
    } else {
      state.entry.container = container;
      state.entry.anchor = anchor;
      state.entry.meta = meta;
      state.entry.composeSubmit = null;
      state.entry.composeInput = null;
    }

    const {trigger, entry} = state;
    trigger.hidden = false;
    if (nonEmpty !== state.lastNonEmpty || meta.label !== state.lastLabel) {
      state.lastNonEmpty = nonEmpty;
      state.lastLabel = meta.label;
      const {icon: name, aria} = triggerMeta(meta.label, nonEmpty);
      decorateIcon(trigger, name, aria);
    }

    const isActive = this.session?.kind === 'block' && this.session.blockId === meta.id;
    const expandedStr = String(isActive);
    if (trigger.getAttribute('aria-expanded') !== expandedStr) {
      trigger.setAttribute('aria-expanded', expandedStr);
    }
    trigger.disabled = Boolean(isActive && this.session.state === 'running');

    this.blocks.set(meta.id, entry);
    if (trigger.parentNode !== anchor) anchor.append(trigger);

    if (isActive) {
      if (this.session.state === 'preview' && this._videoSignature(this.panel.editor.video?.()) !== this.session.expectedSource) {
        this.session.stale = true;
      }
      this._mountBlockBar(entry, {focus: false});
    }
    return trigger;
  }

  buildBlockContext(meta) {
    const ctx = this.buildContext({shotNumber: meta.shotNumber ?? null});
    const editor = this.panel.editor;
    const timing = shotTiming(editor.state, editor.selected, editor.host?.context?.() ?? 39, editor.pickedLayer?.()?.id ?? null);
    if (timing.shots.length) {
      ctx.shots_timing = timing.shots.map((shot, idx) => {
        const nextShot = timing.shots[idx + 1] ?? null;
        let duration = null;
        if (shot.seconds != null) {
          const end = nextShot?.seconds != null ? nextShot.seconds : timing.duration;
          duration = Math.max(0, Math.round((end - shot.seconds) * 1000) / 1000);
        }
        return {
          number: shot.number,
          seconds: shot.seconds,
          duration,
          ...(shot.cut != null ? {cut: shot.cut} : {}),
        };
      });
    }
    return ctx;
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
      const ti = tracks.enabled(state) ? tracks.buildIndex(state) : null;
      const castList = [];
      const seenIds = new Set();
      const addEntity = (entity, label = '') => {
        const lookIdx = lookAt(entity, state.boxes, selected, null, ti);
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
      if (this.session.kind !== 'block' && this.session.fieldId === entry.meta.id) {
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
      kind: 'field',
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
      if (prev.kind === 'block') {
        const block = this.blocks.get(prev.blockId);
        if (block) {
          block.button.setAttribute('aria-expanded', 'false');
          block.button.disabled = false;
          block.composeSubmit = null;
          block.composeInput = null;
          if (restoreFocus) block.button.focus?.();
        }
      } else {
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
    session.expectedSource = this._videoSignature(video);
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

    const liveVideo = this.panel.editor.video?.();
    const payload = {
      field_key: entry.meta.fieldKey,
      ...(entry.meta.fieldPath ? { field_path: entry.meta.fieldPath } : {}),
      ...(liveVideo?.prompt_spec && typeof liveVideo.prompt_spec === 'object' ? { prompt_spec: structuredClone(liveVideo.prompt_spec) } : {}),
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
      session.stale = this._videoSignature(video) !== session.expectedSource;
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
        session.stale = this._videoSignature(video) !== session.expectedSource;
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
    if (this._videoSignature(video) !== session.expectedSource || editor.readOnly?.length) {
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

  _onBlockTriggerClick(entry) {
    if (!this.canAssist()) return;
    if (this.session) {
      if (this.session.kind === 'block' && this.session.blockId === entry.meta.id) {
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
    const origMap = new Map(entry.meta.fields.map((f) => [f.id, String(f.getValue?.() ?? '')]));
    const nonEmpty = [...origMap.values()].some((v) => v.trim() !== '');
    this.session = {
      kind: 'block',
      blockId: entry.meta.id,
      videoId: video.id,
      boxId: box?.id ?? video.id,
      blockKey: entry.meta.blockKey,
      label: entry.meta.label,
      state: 'compose',
      expectedSource: null,
      originalValues: origMap,
      initialMode: nonEmpty ? 'enhance' : 'generate',
      initialFeedback: '',
      feedback: '',
      followUp: '',
      proposals: new Map(),
      hasProposal: false,
      attempt: 0,
      runningKind: null,
      error: '',
      stale: false,
      requestSeq: 0,
      controller: null,
    };
    entry.button.setAttribute('aria-expanded', 'true');
    this._mountBlockBar(entry, {focus: true});
  }

  _mountBlockBar(entry, {focus = false} = {}) {
    this._removeBar();
    const session = this.session;
    if (!session || session.kind !== 'block' || session.blockId !== entry.meta.id) return;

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
      if (session.state === 'running') {
        this._cancelBlockRunning(entry);
      } else {
        this._clearSession({restoreFocus: true});
      }
    });

    let focusTarget = null;

    if (session.state === 'compose') {
      const nonEmpty = entry.meta.fields.some((f) => String(f.getValue?.() ?? '').trim() !== '');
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
          this._submitBlockCompose(entry);
        }
      });

      const submitBtn = btn(nonEmpty ? 'Enhance' : 'Generate', () => this._submitBlockCompose(entry), 'h3ct-primary');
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
      const cancelBtn = btn('Cancel', () => this._cancelBlockRunning(entry));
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

      const list = el('div', 'h3fa-block-preview');
      let changedCount = 0;
      let unchangedKept = 0;

      for (const f of entry.meta.fields) {
        const orig = session.originalValues.get(f.id) ?? '';
        const prop = session.proposals.has(f.id) ? session.proposals.get(f.id) : orig;
        if (prop === orig) {
          if (orig.trim() !== '') unchangedKept += 1;
          continue;
        }
        changedCount += 1;
        const item = el('div', 'h3fa-block-item');
        const head = el('div', 'h3fa-block-item-head');
        const kind = !orig.trim() && prop.trim() ? 'new' : (!prop.trim() && orig.trim() ? 'cleared' : 'updated');
        const badgeText = kind === 'new' ? 'New' : kind === 'cleared' ? 'Cleared' : 'Updated';
        head.append(
          el('span', 'h3fa-block-item-label', f.label),
          el('span', `h3fa-badge h3fa-badge-${kind}`, badgeText),
        );
        if (kind === 'cleared') {
          head.append(btn('Keep', () => {
            session.proposals.set(f.id, orig);
            this._mountBlockBar(entry, {focus: false});
          }));
          item.append(head, el('div', 'h3fa-cleared-val', orig));
        } else {
          const isSingle = Boolean(f.suggestions?.length);
          const ctrl = el(isSingle ? 'input' : 'textarea', isSingle ? 'h3ct-text' : 'h3ct-text h3fa-proposal');
          if (isSingle) {
            ctrl.type = 'text';
            const listId = `h3fa-dl-${this.requestSeq}-${changedCount}`;
            const dl = el('datalist');
            dl.id = listId;
            for (const s of f.suggestions) {
              const o = el('option');
              o.value = s;
              dl.append(o);
            }
            ctrl.setAttribute('list', listId);
            item.append(dl);
          } else {
            ctrl.rows = 2;
          }
          ctrl.value = prop;
          ctrl.setAttribute('aria-label', `Proposed ${f.label}`);
          ctrl.addEventListener('input', () => {
            session.proposals.set(f.id, ctrl.value);
          });
          if (!focusTarget) focusTarget = ctrl;
          item.append(head, ctrl);
        }
        list.append(item);
      }

      if (changedCount === 0) {
        list.append(el('p', 'h3fa-status h3fa-kept-note', 'No changes to apply.'));
      }
      if (unchangedKept > 0) {
        list.append(el('p', 'h3fa-status h3fa-kept-note', `${unchangedKept} unchanged field${unchangedKept === 1 ? '' : 's'} kept`));
      }

      const followUp = el('input', 'h3ct-text h3fa-input');
      followUp.type = 'text';
      followUp.value = session.followUp;
      followUp.placeholder = PLACEHOLDER_FOLLOWUP;
      followUp.setAttribute('aria-label', `Follow-up feedback for ${entry.meta.label}`);

      const acceptBtn = btn('Accept', () => this._acceptBlock(entry), 'h3ct-primary');
      acceptBtn.disabled = Boolean(session.stale || this.panel.editor.readOnly?.length);

      const refineBtn = btn('Refine', () => this._submitBlockRefine(entry));
      const syncRefine = () => {
        refineBtn.disabled = !session.followUp.trim();
      };
      syncRefine();

      followUp.addEventListener('input', () => {
        session.followUp = followUp.value;
        syncRefine();
      });
      followUp.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') {
          event.preventDefault();
          event.stopPropagation();
          if (!refineBtn.disabled) this._submitBlockRefine(entry);
        }
      });

      const tryAgainBtn = btn('Try again', () => this._submitBlockTryAgain(entry));
      const discardBtn = btn('Discard', () => this._clearSession({restoreFocus: true}));

      const followRow = el('div', 'h3fa-row');
      followRow.append(followUp, this._styleSelect(entry));
      const actions = el('div', 'h3fa-row');
      actions.append(acceptBtn, refineBtn, tryAgainBtn, discardBtn);
      bar.append(list, followRow, actions);
      if (!focusTarget) focusTarget = acceptBtn;
    } else if (session.state === 'error') {
      const err = el('p', 'h3pf-error h3fa-error', session.error);
      err.setAttribute('role', 'status');
      err.setAttribute('aria-live', 'polite');
      const retryBtn = btn('Retry', () => this._submitBlockRetry(entry), 'h3ct-primary');
      const cancelBtn = btn('Cancel', () => this._clearSession({restoreFocus: true}));
      const actions = el('div', 'h3fa-row');
      actions.append(retryBtn, cancelBtn);
      bar.append(err, actions);
      focusTarget = retryBtn;
    }

    entry.anchor.after(bar);
    this.bar = bar;
    if (focus) focusTarget?.focus?.();
  }

  _submitBlockCompose(entry) {
    const session = this.session;
    if (!session || session.kind !== 'block' || session.blockId !== entry.meta.id || session.state !== 'compose' || !this.canAssist()) return;
    const editor = this.panel.editor;
    const video = editor.video?.();
    if (!video) return;

    const origMap = new Map(entry.meta.fields.map((f) => [f.id, String(f.getValue?.() ?? '')]));
    const nonEmpty = [...origMap.values()].some((v) => v.trim() !== '');
    session.boxId = editor.box?.()?.id ?? video.id;
    session.videoId = video.id;
    session.expectedSource = this._videoSignature(video);
    session.originalValues = origMap;
    session.initialMode = nonEmpty ? 'enhance' : 'generate';
    session.initialFeedback = session.feedback.trim();
    session.attempt = 0;
    session.error = '';
    session.stale = false;

    this._runBlockRequest(entry, {
      mode: session.initialMode,
      valuesMap: origMap,
      feedback: session.initialFeedback,
      attempt: 0,
      runningKind: session.initialMode,
    });
  }

  _submitBlockRefine(entry) {
    const session = this.session;
    if (!session || session.kind !== 'block' || session.blockId !== entry.meta.id || session.state !== 'preview' || !this.canAssist()) return;
    const followUp = session.followUp.trim();
    if (!followUp) return;
    session.error = '';
    const valuesMap = new Map(entry.meta.fields.map((f) => {
      const orig = session.originalValues.get(f.id) ?? '';
      return [f.id, session.proposals.has(f.id) ? session.proposals.get(f.id) : orig];
    }));
    const anyNonEmpty = [...valuesMap.values()].some((v) => v.trim() !== '');
    this._runBlockRequest(entry, {
      mode: anyNonEmpty ? 'enhance' : 'generate',
      valuesMap,
      feedback: followUp,
      attempt: 0,
      runningKind: 'refine',
    });
  }

  _submitBlockTryAgain(entry) {
    const session = this.session;
    if (!session || session.kind !== 'block' || session.blockId !== entry.meta.id || session.state !== 'preview' || !this.canAssist()) return;
    session.error = '';
    session.attempt += 1;
    this._runBlockRequest(entry, {
      mode: session.initialMode,
      valuesMap: session.originalValues,
      feedback: session.initialFeedback,
      attempt: session.attempt,
      runningKind: session.initialMode,
    });
  }

  _submitBlockRetry(entry) {
    const session = this.session;
    if (!session || session.kind !== 'block' || session.blockId !== entry.meta.id || session.state !== 'error' || !this.canAssist()) return;
    session.error = '';
    this._runBlockRequest(entry, {
      mode: session.initialMode,
      valuesMap: session.originalValues,
      feedback: session.initialFeedback,
      attempt: session.attempt,
      runningKind: session.initialMode,
    });
  }

  _cancelBlockRunning(entry) {
    const session = this.session;
    if (!session || session.kind !== 'block' || session.state !== 'running') return;
    const ctrl = session.controller;
    session.controller = null;
    session.requestSeq = ++this.requestSeq;
    session.runningKind = null;
    session.state = session.hasProposal ? 'preview' : 'compose';
    ctrl?.abort();
    const current = this.blocks.get(session.blockId) ?? entry;
    this._clearAssistNotice();
    this._syncDiscardButton();
    if (current) this._mountBlockBar(current, {focus: true});
  }

  async _runBlockRequest(entry, {mode, valuesMap, feedback, attempt, runningKind}) {
    const session = this.session;
    if (!session || session.kind !== 'block') return;
    const seq = ++this.requestSeq;
    const controller = new AbortController();
    session.requestSeq = seq;
    session.controller = controller;
    session.state = 'running';
    session.runningKind = runningKind;
    session.error = '';

    this._syncDiscardButton();
    this._mountBlockBar(entry, {focus: false});

    const fieldsPayload = entry.meta.fields.map((f) => {
      const itemLabel = typeof f.itemLabel === 'function' ? f.itemLabel() : (f.itemLabel ?? '');
      const dm = typeof f.dialogueMeta === 'function' ? f.dialogueMeta() : f.dialogueMeta;
      return {
        id: f.id,
        field_key: f.fieldKey,
        ...(f.fieldPath ? { field_path: f.fieldPath } : {}),
        label: f.label,
        shot_number: f.shotNumber ?? null,
        item_index: f.itemIndex ?? null,
        item_label: itemLabel,
        current_value: valuesMap.get(f.id) ?? '',
        clearable: Boolean(f.clearable),
        ...(dm ? {dialogue_meta: dm} : {}),
      };
    });

    const liveVideo = this.panel.editor.video?.();
    const payload = {
      block_key: entry.meta.blockKey,
      scope: entry.meta.scope,
      shot_number: entry.meta.shotNumber ?? null,
      ...(liveVideo?.prompt_spec && typeof liveVideo.prompt_spec === 'object' ? { prompt_spec: structuredClone(liveVideo.prompt_spec) } : {}),
      mode,
      style: this.selectedStyle,
      feedback,
      attempt,
      fields: fieldsPayload,
      context: this.buildBlockContext(entry.meta),
    };

    try {
      const res = await this.panel.editor.host.assistPromptBlock(payload, {signal: controller.signal});
      if (this.session !== session || session.requestSeq !== seq || controller.signal.aborted) return;
      const video = this.panel.editor.video?.();
      if (!video || video.id !== session.videoId) {
        this.reset();
        return;
      }
      const fieldMap = res?.fields;
      if (!fieldMap || typeof fieldMap !== 'object') {
        throw new Error('The AI returned an invalid block suggestion. Try again.');
      }

      session.controller = null;
      session.runningKind = null;
      session.proposals = new Map(entry.meta.fields.map((f) => {
        const orig = session.originalValues.get(f.id) ?? '';
        const nextVal = Object.hasOwn(fieldMap, f.id) && typeof fieldMap[f.id] === 'string' ? fieldMap[f.id] : orig;
        return [f.id, nextVal];
      }));
      session.hasProposal = true;
      session.followUp = '';
      session.error = '';
      session.stale = this._videoSignature(video) !== session.expectedSource;
      session.state = 'preview';

      this._syncDiscardButton();
      const liveEntry = this.blocks.get(session.blockId) ?? entry;
      if (liveEntry) this._mountBlockBar(liveEntry, {focus: true});
    } catch (err) {
      if (this.session !== session || session.requestSeq !== seq) return;
      session.controller = null;
      session.runningKind = null;
      if (controller.signal.aborted || err?.name === 'AbortError') {
        session.state = session.hasProposal ? 'preview' : 'compose';
        this._syncDiscardButton();
        const liveEntry = this.blocks.get(session.blockId) ?? entry;
        if (liveEntry) this._mountBlockBar(liveEntry, {focus: true});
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
        session.stale = this._videoSignature(video) !== session.expectedSource;
        session.state = 'preview';
      } else {
        session.state = 'error';
      }
      this._syncDiscardButton();
      const liveEntry = this.blocks.get(session.blockId) ?? entry;
      if (liveEntry) this._mountBlockBar(liveEntry, {focus: true});
    }
  }

  _acceptBlock(entry) {
    const session = this.session;
    if (!session || session.kind !== 'block' || session.blockId !== entry.meta.id || session.state !== 'preview') return;
    const editor = this.panel.editor;
    const video = editor.video?.();
    if (!video || video.id !== session.videoId) {
      this.reset();
      return;
    }
    const liveEntry = this.blocks.get(session.blockId) ?? entry;
    if (this._videoSignature(video) !== session.expectedSource || editor.readOnly?.length) {
      session.stale = true;
      if (liveEntry) this._mountBlockBar(liveEntry, {focus: false});
      return;
    }

    const hasDiff = liveEntry.meta.fields.some((f) => {
      const orig = session.originalValues.get(f.id) ?? '';
      const prop = session.proposals.has(f.id) ? session.proposals.get(f.id) : orig;
      return prop !== orig;
    });
    if (!hasDiff) {
      this._clearSession({restoreFocus: true});
      return;
    }

    const proposalsCopy = new Map(session.proposals);
    const blockId = session.blockId;
    const result = liveEntry.meta.onAccept(proposalsCopy);
    if (result && result.ok === false) {
      session.error = result.error || 'Could not apply block changes.';
      const current = this.blocks.get(blockId) ?? liveEntry;
      if (current) this._mountBlockBar(current, {focus: false});
      return;
    }

    this.session = null;
    this._removeBar();
    this._clearAssistNotice();
    const restored = this.blocks.get(blockId) ?? liveEntry;
    if (restored) {
      restored.button.setAttribute('aria-expanded', 'false');
      restored.button.disabled = false;
      restored.syncIcon();
    }
    this._syncDiscardButton();
    restored?.button?.focus?.();
  }
}
