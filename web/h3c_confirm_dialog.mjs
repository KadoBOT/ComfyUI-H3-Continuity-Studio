// Shared dark-themed accessible confirmation modal (<dialog>) for Studio and ComfyUI graph fallbacks.
// Zero-dependency ES module compatible with browsers and node --test fake_dom.

import {createModalFocusManager} from './h3c_focus_trap.mjs?v=b350e23a78be';
import {ensureThemeStyle} from './h3c_theme.mjs?v=ef6afd558258';

const STYLE_ID = 'h3c-confirm-dialog-style';
const CONFIRM_DIALOG_CSS = `
.h3c-dialog.h3cx-confirm-dialog {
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
.h3cx-confirm-dialog .h3cx-confirm-btn.h3cx-confirm-danger {
  background: var(--h3c-danger);
  border-color: var(--h3c-danger-border);
  color: var(--h3c-text-on-accent);
}
.h3cx-confirm-dialog .h3cx-confirm-btn.h3cx-confirm-danger:hover:not(:disabled) {
  background: var(--h3c-danger-hover);
  border-color: var(--h3c-danger-hover-border);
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
  let focusManager = null;

  const close = (result = false) => {
    if (settled) return;
    settled = true;
    try { dialog.close?.(); } catch {}
    dialog.open = false;
    dialog.remove?.();
    focusManager?.deactivate?.({restoreFocus: true});
    focusManager = null;
    onClose?.(Boolean(result));
    resolvePromise?.(Boolean(result));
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
  const cancelBtn = makeBtn(cancelLabel, cancelLabel, () => close(false), 'h3c-btn h3ct-button h3cx-confirm-btn');
  const confirmTone = danger
    ? 'h3c-btn h3c-btn-danger h3ct-button h3cx-confirm-btn h3cx-confirm-danger'
    : 'h3c-btn h3c-btn-primary h3ct-button h3cx-confirm-btn h3ct-primary';
  const confirmBtn = makeBtn(confirmLabel, confirmLabel, () => close(true), confirmTone);
  actions.append(cancelBtn, confirmBtn);

  dialog.append(header, body, actions);

  dialog.addEventListener?.('cancel', (event) => {
    event.preventDefault?.();
    close(false);
  });
  dialog.addEventListener?.('keydown', (event) => {
    if (event.key === 'Escape') {
      event.preventDefault?.();
      event.stopPropagation?.();
      close(false);
    }
  });
  dialog.addEventListener?.('click', (event) => {
    if (event.target === dialog) close(false);
  });

  const hostEl = container ?? (typeof document !== 'undefined' ? document.body : null);
  focusManager = createModalFocusManager({
    container: dialog,
    inertSiblingsOf: dialog,
    initialFocus: cancelBtn,
    fallbackFocus: fallbackFocus ?? (() => hostEl),
  });

  const promise = new Promise((resolve) => {
    resolvePromise = resolve;
  });

  hostEl?.append?.(dialog);
  if (typeof dialog.showModal === 'function') dialog.showModal();
  else dialog.open = true;
  focusManager.activate({initialFocus: cancelBtn});

  return {promise, dialog, close};
}

/**
 * Convenience wrapper returning `Promise<boolean>` for a confirmation modal.
 */
export function openConfirmDialog(options = {}) {
  return createConfirmDialog(options).promise;
}
