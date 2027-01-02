// The Timeline face and native advanced widgets share the Studio editor's saved state.
import {clipControlState} from './h3c_timeline_model.mjs?v=baa194cdc5dc';
import {ensureFocusStyle, setText} from './h3c_dom.mjs?v=59dbfd6fe908';
import {isBatchActive, isBatchNotice, isBatchPaused, isBatchPausedOnError, isBatchRecoverable} from './h3c_batch_client.mjs?v=133a9cd803f0';
import {FLF_REFMODS_COPY, OPTIONAL_SOCKET_COPY, formatUserError} from './h3c_copy.mjs?v=57ebc74834cd';
import {createAsyncLock, runAsyncAction} from './h3c_async.mjs?v=0bfe6bac6bbe';
export const FACE_HEIGHT = 120;
const STYLE_ID = 'h3ct-face-style';
const CSS = `
.h3ct-face { display: flex; flex-direction: column; flex: none; gap: 4px; width: 100%; height: fit-content; min-height: ${FACE_HEIGHT}px; overflow-y: auto;
  box-sizing: border-box; padding: 4px 2px; color: var(--input-text, #ddd); font: 13px/1.45 system-ui, sans-serif; }
.h3ct-face * { box-sizing: border-box; }
.h3ct-face [hidden] { display: none !important; }
.h3ct-face-summary, .h3ct-face-progress { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.h3ct-face-progress { min-height: 1.45em; color: #aab1bd; }
.h3ct-face-progress.h3ct-face-warn { color: #f0b86c; white-space: normal; }
.h3ct-face-progress.h3ct-face-error { color: #ff8a80; white-space: normal; }
.h3ct-face-actions { display: flex; gap: 6px; flex-wrap: wrap; }
.h3ct-conflict-actions { display: inline-flex; gap: 4px; align-items: center; flex-wrap: wrap; }
.h3ct-conflict-actions[hidden] { display: none !important; }
.h3ct-face button { min-height: 24px; padding: 2px 8px; font: inherit; color: var(--input-text, #ddd); white-space: nowrap; cursor: pointer;
  background: var(--comfy-input-bg, #222); border: 1px solid var(--border-color, #444); border-radius: 4px; }
.h3ct-face button:hover:not(:disabled) { filter: brightness(1.25); }
.h3ct-face button:focus-visible { outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color, #8fbcff); outline-offset: var(--h3c-focus-offset, 1px); }
.h3ct-face button:disabled { opacity: .45; cursor: default; }
.h3ct-face .h3ct-primary { border-color: #2AA9A1; }
`;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function button(text, title, onClick, className = '') {
  const node = el('button', `h3ct-button ${className}`.trim(), text);
  node.type = 'button';
  node.title = title;
  node.addEventListener('click', (event) => {
    event.preventDefault();
    onClick(event);
  });
  return node;
}

export class TimelineFace {
  constructor({open, openStory, showStory, renderNext, renderAll, editor, pauseBatch, resumeBatch, stopBatch, retryFailedBatch, continueRemainingBatch, dismissBatchNotice, onBatchError = null, batchLock = null, optionalSockets = null, onToggleOptionalSockets = null}) {
    ensureFocusStyle();
    if (!document.getElementById(STYLE_ID)) {
      const style = el('style');
      style.id = STYLE_ID;
      style.textContent = CSS;
      document.head.append(style);
    }
    this._onPause = pauseBatch ?? null;
    this._onResume = resumeBatch ?? null;
    this._onStop = stopBatch ?? null;
    this._onRetry = retryFailedBatch ?? null;
    this._onContinue = continueRemainingBatch ?? null;
    this._onDismiss = dismissBatchNotice ?? null;
    this._onBatchError = typeof onBatchError === 'function' ? onBatchError : null;
    this._optionalSockets = typeof optionalSockets === 'function' ? optionalSockets : null;
    this._onToggleOptionalSockets = typeof onToggleOptionalSockets === 'function' ? onToggleOptionalSockets : null;
    this._actionError = null;
    this._directRunning = false;
    this.root = el('div', 'h3ct-face');
    this.root.addEventListener('pointerdown', (event) => event.stopPropagation());
    this.root.addEventListener('keydown', (event) => {
      if (!event.ctrlKey && !event.metaKey && !event.altKey) event.stopPropagation();
    });
    this.summaryEl = el('div', 'h3ct-face-summary');
    this.progressEl = el('div', 'h3ct-face-progress');
    this.progressEl.setAttribute('aria-live', 'polite');
    this.nextButton = button('Render next', 'Queue one run, for the next clip that is not rendered yet', renderNext);
    this.allButton = button('▶ Render', 'Queue one run per clip that is not rendered yet', renderAll, 'h3ct-primary');
    this.generateButton = button('Generate clip', 'Generate the selected clip using its seed mode',
      (event) => editor.queueBox(1, {rebuild: !!(event?.ctrlKey || event?.metaKey)}));
    this._batchLock = batchLock ?? editor?.host?.renderBatchLock ?? createAsyncLock();
    const syncBatchBusy = (busy) => {
      const pausing = !busy && Boolean(this._batchState?.pause_requested);
      for (const btn of this._batchButtons()) {
        if (!btn) continue;
        btn.disabled = busy || (btn === this.pauseButton && pausing);
      }
    };
    this._batchLock.subscribe(syncBatchBusy);
    this.pauseButton = button('Pause', 'Pause after the current clip finishes', () => (
      this._runBatchAction({
        button: this.pauseButton,
        busyLabel: 'Pausing…',
        errorPrefix: 'Could not pause batch',
        action: () => this._onPause?.(),
      })
    ));
    this.pauseButton.hidden = true;
    this.resumeButton = button('Resume', 'Resume the paused server batch', () => (
      this._runBatchAction({
        button: this.resumeButton,
        busyLabel: 'Resuming…',
        errorPrefix: 'Could not resume batch',
        action: () => this._onResume?.(),
      })
    ), 'h3ct-primary');
    this.resumeButton.hidden = true;
    this.skipStepButton = button('Skip step', 'Skip the failed step and continue with the remaining steps', () => (
      this._runBatchAction({
        button: this.skipStepButton,
        busyLabel: 'Skipping…',
        errorPrefix: 'Could not skip failed step',
        action: () => this._onResume?.({skipFailed: true}),
      })
    ));
    this.skipStepButton.hidden = true;
    this.cancelBatchButton = button('Cancel batch', 'Cancel this server batch without affecting other workflows', () => (
      this._runBatchAction({
        button: this.cancelBatchButton,
        busyLabel: 'Cancelling…',
        errorPrefix: 'Could not cancel batch',
        action: () => this._onStop?.({directOnly: false}),
      })
    ));
    this.cancelBatchButton.hidden = true;
    this.stopButton = button('Stop', 'Stop this workflow’s active render or batch without affecting other workflows', () => (
      this._runBatchAction({
        button: this.stopButton,
        busyLabel: 'Stopping…',
        errorPrefix: 'Could not stop render',
        action: () => this._onStop?.({directOnly: Boolean(this._stopDirectOnly)}),
      })
    ));
    this.stopButton.hidden = true;
    this.retryBatchButton = button('Retry failed', 'Requeue this batch starting from the failed step', () => (
      this._runBatchAction({
        button: this.retryBatchButton,
        busyLabel: 'Retrying…',
        errorPrefix: 'Could not retry batch',
        action: () => this._onRetry?.(),
      })
    ), 'h3ct-primary');
    this.retryBatchButton.hidden = true;
    this.continueBatchButton = button('Continue remaining', 'Run a fresh batch preflight for remaining clips and layers', () => (
      this._runBatchAction({
        button: this.continueBatchButton,
        busyLabel: 'Continuing…',
        errorPrefix: 'Could not continue batch',
        action: () => this._onContinue?.(),
      })
    ));
    this.continueBatchButton.hidden = true;
    this.dismissBatchButton = button('Dismiss', 'Dismiss this batch warning', () => {
      this.clearActionError();
      this._onDismiss?.();
    });
    this.dismissBatchButton.hidden = true;
    this.socketsButton = button(
      OPTIONAL_SOCKET_COPY.showSocketsLabel,
      OPTIONAL_SOCKET_COPY.showSocketsTooltip,
      () => {
        if (typeof this._onToggleOptionalSockets !== 'function') return;
        const next = !Boolean(this._optionalSockets?.());
        this._onToggleOptionalSockets(next);
        this.syncOptionalSockets(this._optionalSockets ? Boolean(this._optionalSockets()) : next);
      },
      'h3ct-sockets-toggle',
    );
    this.socketsButton.hidden = !this._onToggleOptionalSockets;
    this._stopDirectOnly = false;
    const actions = el('div', 'h3ct-face-actions');
    actions.append(button('Open Studio', 'Edit this Timeline in a full-window Studio', open));
    if (typeof openStory === 'function') {
      this.storyButton = button('Story', 'Open Studio directly on the AI Story workspace', openStory);
      if (showStory !== undefined) this.storyButton.hidden = !Boolean(showStory);
      actions.append(this.storyButton);
    }
    actions.append(
      this.nextButton,
      this.allButton,
      this.generateButton,
      this.socketsButton,
      this.pauseButton,
      this.resumeButton,
      this.skipStepButton,
      this.cancelBatchButton,
      this.stopButton,
      this.retryBatchButton,
      this.continueBatchButton,
      this.dismissBatchButton,
    );
    this.root.append(this.summaryEl, this.progressEl, actions);
    this.editor = editor;
    if (this._batchLock.busy) syncBatchBusy(true);
    if (this._onToggleOptionalSockets) {
      this.syncOptionalSockets(Boolean(this._optionalSockets?.()));
    }
  }

  syncStory(showStory) {
    if (this.storyButton && showStory !== undefined) {
      this.storyButton.hidden = !Boolean(showStory);
    }
  }

  syncOptionalSockets(expanded = Boolean(this._optionalSockets?.())) {
    const isExpanded = Boolean(expanded);
    if (this.socketsButton) {
      this.socketsButton.hidden = !this._onToggleOptionalSockets;
      setText(
        this.socketsButton,
        isExpanded ? OPTIONAL_SOCKET_COPY.hideSocketsLabel : OPTIONAL_SOCKET_COPY.showSocketsLabel,
      );
      this.socketsButton.title = isExpanded
        ? OPTIONAL_SOCKET_COPY.hideSocketsTooltip
        : OPTIONAL_SOCKET_COPY.showSocketsTooltip;
    }
    if (this.optionalSocketsWidget) {
      this.optionalSocketsWidget.value = isExpanded;
    }
  }

  height() { return Math.max(FACE_HEIGHT, this.root.scrollHeight); }

  mountWidgets(node, {optionalSockets = null, onToggleOptionalSockets = null} = {}) {
    const editor = this.editor;
    this.controls = {};
    const add = (type, name, label, value, callback, options = {}) => {
      const widget = node.addWidget(type, name, value, callback, {...options, serialize:false, advanced:true});
      widget.label = label; widget.advanced = true; widget.serialize = false;
      this.controls[name] = widget;
      return widget;
    };
    const isReadOnly = () => Array.isArray(editor.readOnly) ? editor.readOnly.length > 0 : Boolean(editor.readOnly);
    const edit = (widgetName, controlKey, name, value) => {
      if (isReadOnly() || !editor.box()) return;
      const controls = this.controlState();
      if (this.controls?.[widgetName]?.disabled || controls[controlKey]?.disabled) return;
      const original = editor[name];
      if (!original) return;
      if (original.type === 'checkbox') original.checked = value;
      else original.value = String(value);
      original.dispatchEvent(new Event('change'));
    };
    add('combo','h3c_clip','Selected clip','No clips', value => {
      const idx = this.controls.h3c_clip.options.values.indexOf(value);
      if (idx >= 0) editor.select(idx);
    }, {values:['No clips']});
    add('text','h3c_clip_seed','Clip seed','', value => edit('h3c_clip_seed','seed','seedInput',value), {tooltip:'Unsigned 64-bit integer. Empty initializes a seed once.'});
    add('button','h3c_new_seed','New seed',null, () => {
      if (isReadOnly() || !editor.box()) return;
      const controls = this.controlState();
      if (this.controls.h3c_new_seed?.disabled || controls.newSeed.disabled) return;
      if (editor.rollSeedButton) editor.rollSeedButton.disabled = false;
      editor.rollSeedButton.click();
    });
    add('combo','h3c_clip_seed_mode','Clip seed mode','Fixed', value => edit('h3c_clip_seed_mode','seedMode','seedMode',value.toLowerCase()), {values:['Fixed','Randomize']});
    add('number','h3c_clip_frames','Clip frames',1, value => edit('h3c_clip_frames','frames','framesInput',value), {min:1,max:362,step:10,precision:0});
    add('toggle','h3c_clip_exact','Exact clip length',false, value => edit('h3c_clip_exact','exact','exactInput',value));
    this.joins = {continue:'Continue',transition:'Transition',cut:'Cut',new_scene:'New scene'};
    add('combo','h3c_clip_join','Clip join','Continue', value => edit('h3c_clip_join','join','joinSelect',Object.keys(this.joins).find(key => this.joins[key] === value)), {values:Object.values(this.joins)});
    this.memories = {off:'Off',scene:'Same scene',scene_tail:'Scene tail (latest)',selected:'Selected moments',cast:'Cast'};
    add('combo','h3c_clip_memory','Clip visual memory','Off', value => {
      if (isReadOnly() || !editor.box()) return;
      const controls = this.controlState();
      if (this.controls.h3c_clip_memory?.disabled || controls.memory.disabled) return;
      editor.box().memory = Object.keys(this.memories).find(key => this.memories[key] === value);
      editor.commit();
    }, {values:Object.values(this.memories)});
    add('toggle','h3c_clip_refmods',FLF_REFMODS_COPY.label,false, value => edit('h3c_clip_refmods','refmods','refmodFramesInput',value), {tooltip:editor.refmodFramesField.title});
    if (typeof onToggleOptionalSockets === 'function') {
      this._optionalSockets = typeof optionalSockets === 'function' ? optionalSockets : this._optionalSockets;
      this._onToggleOptionalSockets = onToggleOptionalSockets;
      const widget = node.addWidget('toggle', 'h3c_optional_sockets', Boolean(this._optionalSockets?.()),
        value => {
          const next = Boolean(value);
          this._onToggleOptionalSockets(next);
          this.syncOptionalSockets(this._optionalSockets ? Boolean(this._optionalSockets()) : next);
        }, {
          serialize: false,
          advanced: true,
          tooltip: 'Show or hide unconnected optional reference, still, Story/LLM, and trigger-word sockets on this node.',
        });
      widget.label = 'Show optional sockets';
      widget.advanced = true;
      widget.serialize = false;
      this.optionalSocketsWidget = widget;
      this.syncOptionalSockets(Boolean(this._optionalSockets?.()));
    }
    this.settings();
  }

  controlState() {
    const editor = this.editor;
    const hasContext = typeof editor?.host?.context === 'function';
    return clipControlState(editor?.state, editor?.selected ?? 0, {
      readOnly: editor?.readOnly,
      context: hasContext ? editor.host.context() : undefined,
    });
  }

  settings() {
    const editor = this.editor, box = editor.box(), widgets = this.controls;
    setText(this.generateButton, box ? `Generate clip ${editor.selected + 1}` : 'Generate clip');
    const batchState = typeof editor.host?.batchState === 'function' ? editor.host.batchState() : this._batchState;
    this.generateButton.disabled = !box || editor.boxRenderButton.disabled || !!editor.queueBatch || isBatchActive(batchState);
    this.seedError = box ? editor.seedInput.validationMessage : '';
    if (!widgets) return;
    const hasContext = typeof editor.host?.context === 'function';
    const controls = this.controlState();
    const setDisabled = (widget, disabled) => {
      widget.disabled = disabled;
      widget.options.disabled = disabled;
    };
    widgets.h3c_clip.options.values = controls.clip.values;
    widgets.h3c_clip.value = controls.clip.value;
    setDisabled(widgets.h3c_clip, controls.clip.disabled);
    setDisabled(widgets.h3c_clip_seed, controls.seed.disabled);
    setDisabled(widgets.h3c_new_seed, controls.newSeed.disabled);
    setDisabled(widgets.h3c_clip_seed_mode, controls.seedMode.disabled);
    setDisabled(widgets.h3c_clip_frames, controls.frames.disabled);
    setDisabled(widgets.h3c_clip_exact, controls.exact.disabled);
    setDisabled(widgets.h3c_clip_join, controls.join.disabled);
    setDisabled(widgets.h3c_clip_memory, controls.memory.disabled);
    setDisabled(widgets.h3c_clip_refmods, controls.refmods.disabled);
    if (!controls.hasBox) return;
    if (!this.seedError) widgets.h3c_clip_seed.value = controls.seed.value;
    widgets.h3c_clip_seed_mode.value = controls.seedMode.label;
    widgets.h3c_clip_frames.value = controls.frames.value;
    widgets.h3c_clip_frames.options.max = hasContext
      ? controls.frames.max
      : (Number(editor.framesInput?.max) || controls.frames.max);
    widgets.h3c_clip_exact.value = controls.exact.value;
    widgets.h3c_clip_join.value = this.joins[controls.join.value];
    widgets.h3c_clip_memory.options.values = Object.values(this.memories).filter(value => value !== 'Cast' || controls.memory.allowCast);
    widgets.h3c_clip_memory.value = this.memories[controls.memory.value];
    widgets.h3c_clip_refmods.value = controls.refmods.value;
  }

  _batchButtons() {
    return [
      this.pauseButton,
      this.resumeButton,
      this.skipStepButton,
      this.cancelBatchButton,
      this.stopButton,
      this.retryBatchButton,
      this.continueBatchButton,
    ];
  }

  clearActionError() {
    this._actionError = null;
    if (this.progressEl?.classList?.contains?.('h3ct-face-error')) {
      this.progressEl.classList.remove('h3ct-face-error');
    }
    this.progressEl?.removeAttribute?.('role');
    this.progressEl?.setAttribute?.('aria-live', 'polite');
  }

  _runBatchAction({button: btn = null, busyLabel = null, errorPrefix = 'Batch action failed', action} = {}) {
    return runAsyncAction(
      {
        button: btn,
        busyLabel,
        lock: this._batchLock,
        onBusyChange: (busy) => {
          if (!busy) this._syncBatchButtons();
        },
      },
      async () => {
        this.clearActionError();
        try {
          return await action?.();
        } catch (error) {
          this._showActionError(errorPrefix, error);
          return undefined;
        }
      },
    );
  }

  _showActionError(prefix, error) {
    if (typeof this._onBatchError === 'function' && this._onBatchError(prefix, error) === true) {
      this.clearActionError();
      return;
    }
    const detail = formatUserError(error, 'Something went wrong. Please try again.');
    const message = prefix && !detail.toLowerCase().startsWith(prefix.toLowerCase())
      ? `${prefix}: ${detail}`
      : detail;
    const batch = this._batchState;
    this._actionError = {
      message,
      batchId: batch?.id ?? null,
      batchState: batch?.state ?? null,
      pauseRequested: Boolean(batch?.pause_requested),
      directRunning: Boolean(this._directRunning),
    };
    this.progressEl.classList.remove('h3ct-face-warn');
    this.progressEl.classList.add('h3ct-face-error');
    this.progressEl.setAttribute('role', 'alert');
    this.progressEl.setAttribute('aria-live', 'assertive');
    setText(this.progressEl, message);
    this.progressEl.title = message;
  }

  _syncBatchButtons() {
    const busy = Boolean(this._batchLock?.busy);
    const batchState = this._batchState;
    const pausedOnError = isBatchPausedOnError(batchState);
    const pausing = Boolean(batchState?.pause_requested);
    for (const btn of this._batchButtons()) {
      if (!btn) continue;
      btn.disabled = busy || (btn === this.pauseButton && pausing);
    }
    if (busy) return;
    setText(this.pauseButton, pausing ? 'Pausing…' : 'Pause');
    this.pauseButton.title = pausing
      ? 'Waiting for the current clip to finish before pausing'
      : 'Pause after the current clip finishes';
    setText(this.resumeButton, pausedOnError ? 'Retry' : 'Resume');
    this.resumeButton.title = pausedOnError
      ? 'Retry the failed step and continue the batch'
      : 'Resume the paused server batch';
    setText(this.cancelBatchButton, pausedOnError ? 'Cancel' : 'Cancel batch');
  }

  update({summary, progress, allLabel, canRender, canRenderNext, canRenderAll, showStory, batchState = null, directRunning = false, warn = false, managed = false, pauseBatch, resumeBatch, stopBatch, retryFailedBatch, continueRemainingBatch, dismissBatchNotice, onBatchError}) {
    if (pauseBatch !== undefined) this._onPause = pauseBatch;
    if (resumeBatch !== undefined) this._onResume = resumeBatch;
    if (stopBatch !== undefined) this._onStop = stopBatch;
    if (retryFailedBatch !== undefined) this._onRetry = retryFailedBatch;
    if (continueRemainingBatch !== undefined) this._onContinue = continueRemainingBatch;
    if (dismissBatchNotice !== undefined) this._onDismiss = dismissBatchNotice;
    if (onBatchError !== undefined) this._onBatchError = typeof onBatchError === 'function' ? onBatchError : null;
    if (this._actionError) {
      const stateRecovered = (batchState?.id ?? null) !== this._actionError.batchId
        || (batchState?.state ?? null) !== this._actionError.batchState
        || Boolean(batchState?.pause_requested) !== this._actionError.pauseRequested
        || Boolean(directRunning) !== this._actionError.directRunning;
      if (stateRecovered) {
        this.clearActionError();
      }
    }
    this._batchState = batchState;
    this._directRunning = Boolean(directRunning);
    this.syncStory(showStory);
    this.settings();
    setText(this.summaryEl, summary);
    this.summaryEl.title = summary;
    const active = isBatchActive(batchState);
    if (active) this.generateButton.disabled = true;
    const paused = isBatchPaused(batchState);
    const pausedOnError = isBatchPausedOnError(batchState);
    const isManaged = Boolean(managed || this.editor?.host?.projectAttached === true);
    const hostBatchActive = Boolean(this.editor?.host?.batchActive?.());
    const recoverable = !isManaged && !active && !hostBatchActive && isBatchRecoverable(batchState);
    if (this._actionError && !this.seedError) {
      this.progressEl.classList.remove('h3ct-face-warn');
      this.progressEl.classList.add('h3ct-face-error');
      this.progressEl.setAttribute('role', 'alert');
      this.progressEl.setAttribute('aria-live', 'assertive');
      setText(this.progressEl, this._actionError.message);
      this.progressEl.title = this._actionError.message;
    } else {
      this.progressEl.classList.remove('h3ct-face-error');
      this.progressEl.removeAttribute?.('role');
      this.progressEl.setAttribute?.('aria-live', 'polite');
      this.progressEl.classList.toggle('h3ct-face-warn', !this.seedError && (Boolean(warn) || isBatchNotice(batchState)));
      setText(this.progressEl, this.seedError || progress);
      this.progressEl.title = this.seedError || progress || '';
    }
    setText(this.allButton, allLabel);
    this.nextButton.disabled = !(canRenderNext ?? canRender);
    this.allButton.disabled = !(canRenderAll ?? canRender);
    this.pauseButton.hidden = !active;
    this.resumeButton.hidden = !paused;
    this.skipStepButton.hidden = !pausedOnError;
    this.cancelBatchButton.hidden = !paused;
    this._stopDirectOnly = Boolean(paused && directRunning);
    this.stopButton.hidden = !(active || directRunning);
    this.stopButton.title = this._stopDirectOnly
      ? 'Stop the active single-clip render without cancelling the paused batch'
      : 'Stop this workflow’s active render or batch without affecting other workflows';
    this.retryBatchButton.hidden = !recoverable;
    this.continueBatchButton.hidden = !recoverable;
    this.dismissBatchButton.hidden = !recoverable;
    this._syncBatchButtons();
  }

  showError(message) {
    const summary = 'Timeline error — workflow loaded safely';
    const detail = String(message || 'Unexpected Timeline error; check browser console.');
    setText(this.summaryEl, summary);
    this.summaryEl.title = summary;
    this.progressEl.classList.remove('h3ct-face-warn');
    this.progressEl.classList.add('h3ct-face-error');
    setText(this.progressEl, detail);
    this.progressEl.title = detail;
    this.nextButton.disabled = true;
    this.allButton.disabled = true;
    this.generateButton.disabled = true;
    this.pauseButton.hidden = true;
    this.resumeButton.hidden = true;
    this.skipStepButton.hidden = true;
    this.cancelBatchButton.hidden = true;
    this.stopButton.hidden = true;
    this.retryBatchButton.hidden = true;
    this.continueBatchButton.hidden = true;
    this.dismissBatchButton.hidden = true;
  }
}
