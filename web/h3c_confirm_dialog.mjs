// Shared dark-themed accessible confirmation modal (<dialog>) for Studio and ComfyUI graph fallbacks.
// Zero-dependency ES module compatible with browsers and node --test fake_dom.

import {openAccessibleModalDialog} from './h3c_focus_trap.mjs?v=b350e23a78be';
import {ensureThemeStyle} from './h3c_theme.mjs?v=4c27dec7b1ef';

const STYLE_ID = 'h3c-confirm-dialog-style';
const CONFIRM_DIALOG_CSS = `
.h3c-dialog.h3cx-confirm-dialog[open] {
  max-width: 480px;
  width: min(480px, calc(100vw - 32px));
}
.h3cx-confirm-dialog .h3cx-confirm-message {
  margin: 0;
  font-size: 13px;
  line-height: 1.5;
  color: var(--h3c-text);
}
.h3cx-confirm-dialog .h3cx-confirm-list {
  margin: 0;
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: var(--h3c-warning-accent);
}
.h3cx-confirm-dialog .h3cx-confirm-hint {
  margin: 0;
  font-size: 12px;
  line-height: 1.45;
  color: var(--h3c-text-muted);
}
.h3cx-prompt-dialog .h3cx-prompt-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.h3cx-prompt-dialog .h3cx-prompt-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--h3c-text-strong);
}
.h3cx-prompt-dialog .h3cx-prompt-input {
  width: 100%;
  box-sizing: border-box;
  padding: 8px 10px;
  font-size: 13px;
  line-height: 1.4;
  color: var(--h3c-text-strong);
  background: var(--h3c-surface-recessed);
  border: 1px solid var(--h3c-border-control);
  border-radius: var(--h3c-control-radius);
}
.h3cx-prompt-dialog .h3cx-prompt-input:focus-visible {
  outline: var(--h3c-focus-width) solid var(--h3c-focus-color);
  outline-offset: var(--h3c-focus-offset);
}
.h3cx-prompt-dialog .h3cx-prompt-input[aria-invalid="true"] {
  border-color: var(--h3c-danger-border);
}
.h3cx-prompt-dialog .h3cx-prompt-error {
  margin: 0;
  font-size: 12px;
  line-height: 1.4;
  color: var(--h3c-danger-text);
}
`;

let nextDialogId = 0;

function ensureConfirmDialogStyle() {
  ensureThemeStyle();
  if (typeof document === 'undefined' || !document.head) return;
  if (document.getElementById?.(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = CONFIRM_DIALOG_CSS;
  document.head.append(style);
}

function makeEl(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function makeBtn(label, title, onClick, className = '') {
  const btn = makeEl('button', className, label);
  btn.type = 'button';
  if (title) btn.title = title;
  btn.addEventListener('click', onClick);
  return btn;
}

/**
 * Opens a dark-themed accessible `<dialog role="alertdialog">` modal with focus trapping,
 * Escape/backdrop dismissal, and focus restoration.
 *
 * Returns `{ promise, dialog, close }` so callers can either await `promise` directly or
 * programmatically dismiss the dialog via `close(false)`.
 */
export function createConfirmDialog({
  title = 'Confirm action',
  message = '',
  warnings = [],
  hint = '',
  confirmLabel = 'Confirm',
  cancelLabel = 'Cancel',
  closeLabel = 'Close modal',
  danger = false,
  container = null,
  fallbackFocus = null,
  onClose = null,
} = {}) {
  ensureConfirmDialogStyle();

  const uid = ++nextDialogId;
  const titleId = `h3cx-confirm-title-${uid}`;
  const descId = `h3cx-confirm-desc-${uid}`;

  const dialog = makeEl('dialog', 'h3c-dialog h3cx-export-dialog h3cx-confirm-dialog');
  dialog.setAttribute('data-h3c-surface', '');
  dialog.setAttribute('role', 'alertdialog');
  dialog.setAttribute('aria-modal', 'true');
  dialog.setAttribute('aria-labelledby', titleId);
  dialog.setAttribute('aria-describedby', descId);

  let settled = false;
  let resolvePromise = null;
  let dialogController = null;
  let pendingResult = false;

  const settle = (result) => {
    if (settled) return;
    settled = true;
    onClose?.(Boolean(result));
    resolvePromise?.(Boolean(result));
  };

  const close = (result = false) => {
    if (settled) return;
    pendingResult = Boolean(result);
    if (dialogController) {
      dialogController.close({restoreFocus: true, reason: pendingResult ? 'confirm' : 'cancel'});
    } else {
      try { dialog.close?.(); } catch {}
      dialog.open = false;
      dialog.remove?.();
    }
    settle(pendingResult);
  };

  const header = makeEl('div', 'h3c-dialog-head h3cx-export-header');
  const heading = makeEl('h2', 'h3c-dialog-title', String(title));
  heading.id = titleId;
  const closeX = makeBtn('×', cancelLabel, () => close(false), 'h3c-dialog-close h3cx-export-close');
  closeX.setAttribute('aria-label', closeLabel);
  header.append(heading, closeX);

  const body = makeEl('div', 'h3c-dialog-body h3cx-export-body');
  const descWrap = makeEl('div', 'h3cx-confirm-desc');
  descWrap.id = descId;

  const paragraphs = String(message ?? '')
    .split(/\n{2,}/)
    .map((part) => part.trim())
    .filter(Boolean);
  if (paragraphs.length === 0) {
    descWrap.append(makeEl('p', 'h3cx-confirm-message', ''));
  } else {
    for (const para of paragraphs) {
      descWrap.append(makeEl('p', 'h3cx-confirm-message', para));
    }
  }
  body.append(descWrap);

  const warningItems = Array.isArray(warnings) ? warnings.filter((w) => w != null && String(w).trim() !== '') : [];
  if (warningItems.length > 0) {
    const list = makeEl('ul', 'h3cx-confirm-list');
    for (const item of warningItems) list.append(makeEl('li', null, String(item)));
    body.append(list);
  }

  if (hint) {
    body.append(makeEl('p', 'h3cx-confirm-hint', String(hint)));
  }

  const actions = makeEl('div', 'h3c-dialog-foot h3cx-export-actions');
  const cancelBtn = makeBtn(cancelLabel, cancelLabel, () => close(false), 'h3c-btn h3cx-confirm-btn');
  const confirmTone = danger
    ? 'h3c-btn h3c-btn-danger h3cx-confirm-btn h3cx-confirm-danger'
    : 'h3c-btn h3c-btn-primary h3cx-confirm-btn';
  const confirmBtn = makeBtn(confirmLabel, confirmLabel, () => close(true), confirmTone);
  actions.append(cancelBtn, confirmBtn);

  dialog.append(header, body, actions);

  const hostEl = container ?? (typeof document !== 'undefined' ? document.body : null);
  const promise = new Promise((resolve) => {
    resolvePromise = resolve;
  });

  dialogController = openAccessibleModalDialog(dialog, {
    mount: hostEl,
    initialFocus: cancelBtn,
    fallbackFocus: fallbackFocus ?? (() => hostEl),
    removeOnClose: true,
    stopKeydownPropagation: true,
    onClose: () => {
      settle(pendingResult);
    },
  });

  return {promise, dialog, close};
}

/**
 * Convenience wrapper returning `Promise<boolean>` for a confirmation modal.
 */
export function openConfirmDialog(options = {}) {
  return createConfirmDialog(options).promise;
}

/**
 * Opens a dark-themed accessible `<dialog role="dialog">` text prompt modal with focus trapping,
 * prefilled input, Enter submit, blank-name validation, Escape/backdrop dismissal, and focus restoration.
 *
 * Returns `{ promise, dialog, input, close }` where `promise` resolves to the trimmed string value
 * on submit or `null` on cancel.
 */
export function createPromptDialog({
  title = 'Enter value',
  message = '',
  label = 'Name',
  defaultValue = '',
  placeholder = '',
  hint = '',
  confirmLabel = 'Save',
  cancelLabel = 'Cancel',
  closeLabel = 'Close modal',
  emptyError = 'Please enter a name.',
  allowEmpty = false,
  container = null,
  fallbackFocus = null,
  onClose = null,
} = {}) {
  ensureConfirmDialogStyle();

  const uid = ++nextDialogId;
  const titleId = `h3cx-prompt-title-${uid}`;
  const descId = `h3cx-prompt-desc-${uid}`;
  const hintId = `h3cx-prompt-hint-${uid}`;
  const inputId = `h3cx-prompt-input-${uid}`;
  const errorId = `h3cx-prompt-error-${uid}`;

  const dialog = makeEl('dialog', 'h3c-dialog h3cx-export-dialog h3cx-confirm-dialog h3cx-prompt-dialog');
  dialog.setAttribute('data-h3c-surface', '');
  dialog.setAttribute('role', 'dialog');
  dialog.setAttribute('aria-modal', 'true');
  dialog.setAttribute('aria-labelledby', titleId);

  let settled = false;
  let resolvePromise = null;
  let dialogController = null;
  let pendingResult = null;

  const settle = (result) => {
    if (settled) return;
    settled = true;
    const normalized = result == null ? null : String(result);
    onClose?.(normalized);
    resolvePromise?.(normalized);
  };

  const close = (result = null) => {
    if (settled) return;
    pendingResult = result == null ? null : String(result);
    if (dialogController) {
      dialogController.close({restoreFocus: true, reason: pendingResult != null ? 'confirm' : 'cancel'});
    } else {
      try { dialog.close?.(); } catch {}
      dialog.open = false;
      dialog.remove?.();
    }
    settle(pendingResult);
  };

  const header = makeEl('div', 'h3c-dialog-head h3cx-export-header');
  const heading = makeEl('h2', 'h3c-dialog-title', String(title));
  heading.id = titleId;
  const closeX = makeBtn('×', cancelLabel, () => close(null), 'h3c-dialog-close h3cx-export-close');
  closeX.setAttribute('aria-label', closeLabel);
  header.append(heading, closeX);

  const body = makeEl('div', 'h3c-dialog-body h3cx-export-body');
  const paragraphs = String(message ?? '')
    .split(/\n{2,}/)
    .map((part) => part.trim())
    .filter(Boolean);
  if (paragraphs.length > 0) {
    const descWrap = makeEl('div', 'h3cx-confirm-desc');
    descWrap.id = descId;
    for (const para of paragraphs) {
      descWrap.append(makeEl('p', 'h3cx-confirm-message', para));
    }
    body.append(descWrap);
    dialog.setAttribute('aria-describedby', descId);
  }

  const field = makeEl('div', 'h3cx-prompt-field');
  const fieldLabel = makeEl('label', 'h3cx-prompt-label', String(label));
  fieldLabel.setAttribute('for', inputId);
  const input = makeEl('input', 'h3cx-prompt-input');
  input.type = 'text';
  input.id = inputId;
  input.value = String(defaultValue ?? '');
  if (placeholder) input.placeholder = String(placeholder);

  const errorEl = makeEl('p', 'h3cx-prompt-error', '');
  errorEl.id = errorId;
  errorEl.setAttribute('role', 'alert');
  errorEl.hidden = true;

  const clearError = () => {
    errorEl.textContent = '';
    errorEl.hidden = true;
    input.removeAttribute('aria-invalid');
    input.removeAttribute('aria-describedby');
  };

  const submit = () => {
    const trimmed = String(input.value ?? '').trim();
    if (!allowEmpty && !trimmed) {
      errorEl.textContent = String(emptyError || 'Please enter a name.');
      errorEl.hidden = false;
      input.setAttribute('aria-invalid', 'true');
      input.setAttribute('aria-describedby', errorId);
      input.focus?.();
      return;
    }
    clearError();
    close(trimmed);
  };

  input.addEventListener('input', () => {
    if (!errorEl.hidden && (allowEmpty || String(input.value ?? '').trim())) {
      clearError();
    }
  });
  input.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.isComposing && event.keyCode !== 229) {
      event.preventDefault?.();
      event.stopPropagation?.();
      submit();
    }
  });

  field.append(fieldLabel, input, errorEl);
  body.append(field);

  if (hint) {
    const hintEl = makeEl('p', 'h3cx-confirm-hint', String(hint));
    hintEl.id = hintId;
    const describedBy = dialog.getAttribute('aria-describedby');
    dialog.setAttribute('aria-describedby', describedBy ? `${describedBy} ${hintId}` : hintId);
    body.append(hintEl);
  }

  const actions = makeEl('div', 'h3c-dialog-foot h3cx-export-actions');
  const cancelBtn = makeBtn(cancelLabel, cancelLabel, () => close(null), 'h3c-btn h3cx-confirm-btn');
  const confirmBtn = makeBtn(confirmLabel, confirmLabel, submit, 'h3c-btn h3c-btn-primary h3cx-confirm-btn');
  actions.append(cancelBtn, confirmBtn);

  dialog.append(header, body, actions);

  const hostEl = container ?? (typeof document !== 'undefined' ? document.body : null);
  const promise = new Promise((resolve) => {
    resolvePromise = resolve;
  });

  dialogController = openAccessibleModalDialog(dialog, {
    mount: hostEl,
    initialFocus: input,
    fallbackFocus: fallbackFocus ?? (() => hostEl),
    removeOnClose: true,
    stopKeydownPropagation: true,
    onClose: () => {
      settle(pendingResult);
    },
  });
  input.select?.();

  return {promise, dialog, input, close};
}

/**
 * Convenience wrapper returning `Promise<string | null>` for a text prompt modal.
 */
export function openPromptDialog(options = {}) {
  return createPromptDialog(options).promise;
}
