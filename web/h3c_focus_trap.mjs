// Shared modal focus manager for Studio dialogs and interactive popovers.
// Plain DOM without ComfyUI imports so it works identically in browsers and node --test fake_dom.

const FOCUSABLE_TAGS = new Set(['BUTTON', 'INPUT', 'SELECT', 'TEXTAREA', 'SUMMARY']);
const PORTAL_CLASSES = ['h3cc-popover', 'h3cam', 'h3cm-card'];

const STATE_KEY = Symbol.for('h3c.modalFocusState');
const sharedState = globalThis[STATE_KEY] ?? (globalThis[STATE_KEY] = {
  activeStack: [],
  handledKeyEvents: new WeakSet(),
  activeDialogControllers: new WeakMap(),
});
const { activeStack, handledKeyEvents } = sharedState;
const activeDialogControllers = sharedState.activeDialogControllers
  ?? (sharedState.activeDialogControllers = new WeakMap());

function resolveNode(value) {
  return typeof value === 'function' ? value() : (value ?? null);
}

function isHiddenNode(node) {
  if (!node) return true;
  if (node.hidden || node.getAttribute?.('hidden') != null) return true;
  if (node.style?.display === 'none' || node.style?.visibility === 'hidden') return true;
  return false;
}

function isInertNode(node) {
  if (!node) return false;
  return Boolean(node.inert) || node.getAttribute?.('inert') != null;
}

function isNodeUnavailable(node) {
  for (let cur = node; cur; cur = cur.parentNode) {
    if (isHiddenNode(cur) || isInertNode(cur)) return true;
  }
  return false;
}

function isConnectedElement(node) {
  if (!node || typeof node.focus !== 'function') return false;
  if ('isConnected' in node) return Boolean(node.isConnected);
  return true;
}

function parseTabIndex(node) {
  const attr = node.getAttribute?.('tabindex');
  if (attr != null && attr !== '') {
    const parsed = Number.parseInt(String(attr), 10);
    if (!Number.isNaN(parsed)) return parsed;
  }
  return null;
}

function isFocusableElement(node) {
  if (!node || (node.nodeType != null && node.nodeType !== 1)) return false;
  if (isHiddenNode(node) || isInertNode(node)) return false;
  const tag = String(node.tagName ?? '').toUpperCase();
  const explicitTabIndex = parseTabIndex(node);
  if (explicitTabIndex != null && explicitTabIndex < 0) return false;
  if (typeof node.tabIndex === 'number' && node.tabIndex < 0 && explicitTabIndex == null) return false;

  if (FOCUSABLE_TAGS.has(tag)) {
    if (tag === 'INPUT' && String(node.type ?? '').toLowerCase() === 'hidden') return false;
    if (node.disabled || node.getAttribute?.('disabled') != null) return false;
    return true;
  }
  if (tag === 'A') {
    return node.getAttribute?.('href') != null || Boolean(node.href);
  }
  return explicitTabIndex != null && explicitTabIndex >= 0;
}

/**
 * Returns all visible, enabled, non-inert focusable descendants of `container` in document order.
 */
export function getFocusableElements(container) {
  if (!container) return [];
  const out = [];
  const walk = (node, isRoot) => {
    if (!node || (node.nodeType != null && node.nodeType !== 1)) return;
    if (!isRoot && (isHiddenNode(node) || isInertNode(node))) return;
    if (!isRoot && isFocusableElement(node)) out.push(node);

    const tag = String(node.tagName ?? '').toUpperCase();
    if (!isRoot && tag === 'DETAILS' && !node.open && node.getAttribute?.('open') == null) {
      for (const child of node.children ?? []) {
        if (String(child.tagName ?? '').toUpperCase() === 'SUMMARY') walk(child, false);
      }
      return;
    }
    for (const child of node.children ?? []) walk(child, false);
  };
  walk(container, true);
  return out;
}

function isOpenNativeDialog(node) {
  if (!node) return false;
  return String(node.tagName ?? '').toUpperCase() === 'DIALOG'
    && (Boolean(node.open) || node.getAttribute?.('open') != null);
}

function closestOpenNativeDialog(node) {
  for (let cur = node; cur; cur = cur.parentNode) {
    if (isOpenNativeDialog(cur)) return cur;
  }
  return null;
}

function hasBlockingNativeDialog(container, target) {
  if (!container) return false;
  const openDialog = closestOpenNativeDialog(target)
    ?? closestOpenNativeDialog(typeof document !== 'undefined' ? document.activeElement : null);
  if (!openDialog) return false;
  // If `container` lives inside this open <dialog> (e.g. LibraryManager.confirmBar),
  // this layer is above the <dialog> and should stay active.
  if (openDialog === container || openDialog.contains?.(container)) return false;
  return true;
}

function isDefaultExemptPortal(node) {
  if (!node || (node.nodeType != null && node.nodeType !== 1)) return false;
  if (isOpenNativeDialog(node)) return true;
  for (const cls of PORTAL_CLASSES) {
    if (node.classList?.contains?.(cls)) return true;
  }
  for (const layer of activeStack) {
    const layerContainer = layer.getContainer();
    if (layerContainer && (node === layerContainer || node.contains?.(layerContainer))) return true;
  }
  return false;
}

function ensureContainerFocusable(container) {
  if (!container) return;
  const attr = container.getAttribute?.('tabindex');
  if (attr == null && typeof container.tabIndex !== 'number') {
    container.tabIndex = -1;
  }
}

function safeFocus(node, preventScroll) {
  if (!node || typeof node.focus !== 'function') return false;
  try {
    node.focus(preventScroll ? { preventScroll: true } : undefined);
    return true;
  } catch {
    try {
      node.focus();
      return true;
    } catch {
      return false;
    }
  }
}

/**
 * Returns a shallow copy of the currently active modal focus layers (bottom to top).
 */
export function getActiveModalLayers() {
  return [...activeStack];
}

/**
 * Creates a reusable modal focus manager that handles initial focus, ordered nested
 * modal stacking, Tab / Shift+Tab wrapping, focusin re-containment, sibling `inert`
 * management, and opener focus restoration with fallback support.
 */
export function createModalFocusManager(baseOptions = {}) {
  let active = false;
  let opts = { ...baseOptions };
  let containerEl = null;
  let boundContainer = null;
  let previousFocus = null;
  const markedInert = new Set();

  const getContainer = () => containerEl ?? resolveNode(opts.container);
  const isTopmost = () => active && activeStack.length > 0 && activeStack.at(-1) === layer;

  const focusInside = (customInitial) => {
    const container = getContainer();
    if (!container) return false;
    const preventScroll = opts.preventScroll !== false;
    const preferred = resolveNode(customInitial ?? opts.initialFocus);
    if (preferred && typeof preferred.focus === 'function' && !isNodeUnavailable(preferred)) {
      if (preferred === container || container.contains?.(preferred)) {
        if (preferred === container) ensureContainerFocusable(container);
        return safeFocus(preferred, preventScroll);
      }
    }
    const focusables = getFocusableElements(container);
    if (focusables.length > 0) {
      return safeFocus(focusables[0], preventScroll);
    }
    ensureContainerFocusable(container);
    return safeFocus(container, preventScroll);
  };

  const applyInert = () => {
    const target = resolveNode(opts.inertSiblingsOf);
    const parent = target?.parentNode;
    if (!target || !parent) return;
    const isBody = typeof document !== 'undefined' && parent === document.body;
    const customExempt = typeof opts.inertExempt === 'function' ? opts.inertExempt : null;

    for (const sibling of parent.children ?? []) {
      if (sibling === target) continue;
      if (isInertNode(sibling)) continue;
      if (isBody && isDefaultExemptPortal(sibling)) continue;
      if (customExempt && customExempt(sibling)) continue;
      sibling.inert = true;
      sibling.setAttribute?.('inert', '');
      markedInert.add(sibling);
    }
  };

  const clearInert = () => {
    for (const node of markedInert) {
      node.inert = false;
      node.removeAttribute?.('inert');
    }
    markedInert.clear();
  };

  const onKeyDown = (event) => {
    if (!event || !isTopmost()) return;
    if (event.key !== 'Tab') return;
    if (handledKeyEvents.has(event)) return;

    const container = getContainer();
    if (!container) return;
    if (hasBlockingNativeDialog(container, event.target)) return;

    handledKeyEvents.add(event);
    const preventScroll = opts.preventScroll !== false;
    const focusables = getFocusableElements(container);
    if (!focusables.length) {
      event.preventDefault?.();
      event.stopPropagation?.();
      ensureContainerFocusable(container);
      safeFocus(container, preventScroll);
      return;
    }

    const first = focusables[0];
    const last = focusables.at(-1);
    const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
    const inside = Boolean(activeEl && container.contains?.(activeEl));

    if (event.shiftKey) {
      if (!inside || activeEl === first || activeEl === container) {
        event.preventDefault?.();
        event.stopPropagation?.();
        safeFocus(last, preventScroll);
      }
    } else if (!inside || activeEl === last || activeEl === container) {
      event.preventDefault?.();
      event.stopPropagation?.();
      safeFocus(first, preventScroll);
    }
  };

  const onFocusIn = (event) => {
    if (!event || !isTopmost()) return;
    const container = getContainer();
    if (!container) return;
    const target = event.target;
    if (!target || target === container || container.contains?.(target)) return;
    if (hasBlockingNativeDialog(container, target)) return;
    focusInside(null);
  };

  const bindContainerListener = (nextContainer) => {
    if (boundContainer === nextContainer) return;
    boundContainer?.removeEventListener?.('keydown', onKeyDown);
    boundContainer = nextContainer ?? null;
    boundContainer?.addEventListener?.('keydown', onKeyDown);
  };

  const attachListeners = () => {
    bindContainerListener(getContainer());
    if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
      document.addEventListener('keydown', onKeyDown, true);
      document.addEventListener('focusin', onFocusIn, true);
    }
    if (typeof globalThis.addEventListener === 'function' && globalThis !== (typeof document !== 'undefined' ? document : null)) {
      globalThis.addEventListener('keydown', onKeyDown, true);
    }
  };

  const detachListeners = () => {
    bindContainerListener(null);
    if (typeof document !== 'undefined' && typeof document.removeEventListener === 'function') {
      document.removeEventListener('keydown', onKeyDown, true);
      document.removeEventListener('focusin', onFocusIn, true);
    }
    if (typeof globalThis.removeEventListener === 'function' && globalThis !== (typeof document !== 'undefined' ? document : null)) {
      globalThis.removeEventListener('keydown', onKeyDown, true);
    }
  };

  const removeFromStack = () => {
    const idx = activeStack.indexOf(layer);
    if (idx >= 0) activeStack.splice(idx, 1);
  };

  const restorePreviousFocus = () => {
    const preventScroll = opts.preventScroll !== false;
    const docBody = typeof document !== 'undefined' ? document.body : null;
    const docEl = typeof document !== 'undefined' ? document.documentElement : null;

    const canFocus = (el) => {
      if (!el || el === docBody || el === docEl) return false;
      if (!isConnectedElement(el)) return false;
      if (isNodeUnavailable(el)) return false;
      return true;
    };

    const prev = previousFocus;
    previousFocus = null;
    if (canFocus(prev)) {
      safeFocus(prev, preventScroll);
      return true;
    }

    const fallback = resolveNode(opts.fallbackFocus);
    if (canFocus(fallback)) {
      safeFocus(fallback, preventScroll);
      return true;
    }

    const parentLayer = activeStack.at(-1);
    const parentContainer = parentLayer?.getContainer?.();
    if (parentContainer && isConnectedElement(parentContainer) && !isNodeUnavailable(parentContainer)) {
      const curActive = typeof document !== 'undefined' ? document.activeElement : null;
      if (!curActive || !parentContainer.contains?.(curActive)) {
        ensureContainerFocusable(parentContainer);
        safeFocus(parentContainer, preventScroll);
      }
      return true;
    }
    return false;
  };

  const layer = {
    getContainer,
    isActive: () => active,

    activate(overrides = {}) {
      opts = { ...opts, ...overrides };
      const nextContainer = resolveNode(opts.container);
      if (!nextContainer) return false;
      containerEl = nextContainer;

      if (!active) {
        previousFocus = 'previousFocus' in overrides
          ? overrides.previousFocus
          : (typeof document !== 'undefined' ? document.activeElement ?? null : null);
        active = true;
        removeFromStack();
        activeStack.push(layer);
        if (opts.setAriaModal !== false) {
          containerEl.setAttribute?.('aria-modal', 'true');
        }
        ensureContainerFocusable(containerEl);
        applyInert();
        attachListeners();
      } else {
        removeFromStack();
        activeStack.push(layer);
        if (opts.setAriaModal !== false) {
          containerEl.setAttribute?.('aria-modal', 'true');
        }
        ensureContainerFocusable(containerEl);
        bindContainerListener(containerEl);
      }

      if (overrides.focus !== false) {
        focusInside(overrides.initialFocus);
      }
      return true;
    },

    update(overrides = {}) {
      opts = { ...opts, ...overrides };
      if (!active) return;
      const nextContainer = resolveNode(opts.container);
      if (nextContainer) {
        containerEl = nextContainer;
        if (opts.setAriaModal !== false) {
          containerEl.setAttribute?.('aria-modal', 'true');
        }
        ensureContainerFocusable(containerEl);
        bindContainerListener(containerEl);
      }
    },

    deactivate({ restoreFocus } = {}) {
      if (!active) return false;
      const shouldRestore = restoreFocus !== undefined ? Boolean(restoreFocus) : (opts.restoreFocus !== false);
      const closingContainer = containerEl;
      active = false;
      removeFromStack();
      detachListeners();
      clearInert();
      if (opts.clearAriaModalOnDeactivate && closingContainer) {
        closingContainer.removeAttribute?.('aria-modal');
      }
      containerEl = null;

      if (shouldRestore) {
        restorePreviousFocus();
      } else {
        previousFocus = null;
      }
      return true;
    },
  };

  return layer;
}

/**
 * Opens a native `<dialog>` with consistent modal accessibility:
 * - Captures `previousFocus` BEFORE `dialog.showModal()` so browser focus shifts do not overwrite the opener.
 * - Ensures `aria-modal="true"` and `data-h3c-surface=""` are present and mounts the dialog if disconnected.
 * - Opens via `showModal()` when available, falling back to `dialog.open = true` + `open` attribute.
 * - Activates `createModalFocusManager` with Tab wrapping, focusin re-containment, sibling `inert`, and focus restoration.
 * - Wires `keydown` (Escape), `cancel`, optional backdrop `click`, and `close` events with idempotent cleanup.
 */
export function openAccessibleModalDialog(dialog, options = {}) {
  if (!dialog) {
    return {
      dialog: null,
      focusManager: null,
      isOpen: () => false,
      getPreviousFocus: () => null,
      close: () => false,
    };
  }

  const explicitPrev = 'previousFocus' in options && options.previousFocus != null
    ? resolveNode(options.previousFocus)
    : null;
  const capturedPreviousFocus = explicitPrev
    ?? (typeof document !== 'undefined' ? document.activeElement ?? null : null);

  const existingEntry = activeDialogControllers.get(dialog);
  if (existingEntry) {
    existingEntry.teardown();
  }

  const mountTarget = options.mount === undefined
    ? (typeof document !== 'undefined' ? document.body : null)
    : resolveNode(options.mount);
  const isDialogConnected = () => ('isConnected' in dialog ? Boolean(dialog.isConnected) : Boolean(dialog.parentNode));
  if (mountTarget && !isDialogConnected() && dialog.parentNode !== mountTarget) {
    mountTarget.append?.(dialog);
  }
  if (!isDialogConnected() && !dialog.parentNode) {
    return {
      dialog,
      focusManager: null,
      isOpen: () => false,
      getPreviousFocus: () => capturedPreviousFocus,
      close: () => false,
    };
  }

  if (options.setAriaModal !== false) {
    dialog.setAttribute?.('aria-modal', 'true');
  }
  if (options.setSurface !== false && dialog.getAttribute?.('data-h3c-surface') == null) {
    dialog.setAttribute?.('data-h3c-surface', '');
  }

  if (!dialog.open) {
    if (typeof dialog.showModal === 'function') {
      try {
        dialog.showModal();
      } catch {
        dialog.open = true;
        dialog.setAttribute?.('open', '');
      }
    } else {
      dialog.open = true;
      dialog.setAttribute?.('open', '');
    }
    if (!dialog.open) dialog.open = true;
  }

  const focusManager = createModalFocusManager({
    container: dialog,
    inertSiblingsOf: options.inertSiblingsOf === undefined ? dialog : options.inertSiblingsOf,
    initialFocus: options.initialFocus,
    fallbackFocus: options.fallbackFocus,
    inertExempt: options.inertExempt,
    preventScroll: options.preventScroll,
    setAriaModal: options.setAriaModal,
    clearAriaModalOnDeactivate: options.clearAriaModalOnDeactivate,
    restoreFocus: options.restoreFocus,
  });

  focusManager.activate({
    previousFocus: capturedPreviousFocus,
    initialFocus: options.initialFocus,
    focus: options.focus,
  });

  let closed = false;
  const closeOnBackdrop = options.closeOnBackdrop !== false;
  const stopKeydownPropagation = Boolean(options.stopKeydownPropagation);

  const detach = () => {
    dialog.removeEventListener?.('keydown', onKeyDown);
    dialog.removeEventListener?.('cancel', onCancel);
    if (closeOnBackdrop) dialog.removeEventListener?.('click', onBackdropClick);
    dialog.removeEventListener?.('close', onNativeClose);
  };

  const close = ({ restoreFocus, reason = 'programmatic' } = {}) => {
    if (closed) return false;
    closed = true;
    if (activeDialogControllers.get(dialog)?.controller === controller) {
      activeDialogControllers.delete(dialog);
    }
    detach();

    options.onBeforeClose?.({ reason, restoreFocus: restoreFocus !== false });

    if (dialog.open || dialog.getAttribute?.('open') != null) {
      try {
        if (typeof dialog.close === 'function') dialog.close();
        else dialog.open = false;
      } catch {
        dialog.open = false;
      }
      if (dialog.open) dialog.open = false;
      dialog.removeAttribute?.('open');
    }

    if (options.removeOnClose) {
      dialog.remove?.();
    }

    try {
      focusManager.deactivate(restoreFocus === undefined ? undefined : { restoreFocus: Boolean(restoreFocus) });
    } catch {
      // Ignore focus restoration errors in detached DOMs.
    }

    options.onClose?.({ reason, restoreFocus: restoreFocus !== false });
    return true;
  };

  const requestDismiss = (reason, event) => {
    if (closed) return false;
    if (typeof options.canDismiss === 'function' && options.canDismiss({ reason, event }) === false) {
      return false;
    }
    if (typeof options.beforeCancel === 'function' && options.beforeCancel({ reason, event }) === false) {
      return false;
    }
    return close({ restoreFocus: true, reason });
  };

  const onKeyDown = (event) => {
    if (!event) return;
    if (stopKeydownPropagation) event.stopPropagation?.();
    if (event.key !== 'Escape' || event.defaultPrevented) return;
    if (event.isComposing || event.keyCode === 229) return;
    if (hasBlockingNativeDialog(dialog, event.target)) return;
    event.preventDefault?.();
    event.stopPropagation?.();
    requestDismiss('escape', event);
  };

  const onCancel = (event) => {
    event?.preventDefault?.();
    event?.stopPropagation?.();
    requestDismiss('cancel', event);
  };

  const onBackdropClick = (event) => {
    if (!event || event.target !== dialog) return;
    if (event.detail === 0 && event.clientX === 0 && event.clientY === 0) return;
    if (
      typeof event.clientX === 'number'
      && typeof event.clientY === 'number'
      && typeof dialog.getBoundingClientRect === 'function'
    ) {
      const r = dialog.getBoundingClientRect();
      if (r && r.width > 0 && r.height > 0) {
        const inside = event.clientY >= r.top && event.clientY <= r.top + r.height
          && event.clientX >= r.left && event.clientX <= r.left + r.width;
        if (inside) return;
      }
    }
    requestDismiss('backdrop', event);
  };

  const onNativeClose = () => {
    if (closed || dialog.open) return;
    close({ restoreFocus: true, reason: 'close' });
  };

  dialog.addEventListener?.('keydown', onKeyDown);
  dialog.addEventListener?.('cancel', onCancel);
  if (closeOnBackdrop) dialog.addEventListener?.('click', onBackdropClick);
  dialog.addEventListener?.('close', onNativeClose);

  const controller = {
    dialog,
    focusManager,
    isOpen: () => !closed && Boolean(dialog.open),
    getPreviousFocus: () => capturedPreviousFocus,
    close,
  };

  const teardown = () => {
    if (closed) return;
    closed = true;
    if (activeDialogControllers.get(dialog)?.controller === controller) {
      activeDialogControllers.delete(dialog);
    }
    detach();
    try {
      focusManager.deactivate({ restoreFocus: false });
    } catch {
      // Ignore focus deactivation errors in detached DOMs.
    }
  };

  activeDialogControllers.set(dialog, { controller, teardown });

  return controller;
}

