// Lightweight shared focus management helpers for Studio overlays, drawers, and dialogs.

const FOCUSABLE_SELECTOR = [
  'a[href]',
  'button:not([disabled])',
  'input:not([disabled]):not([type="hidden"])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  'summary',
  '[tabindex]:not([tabindex="-1"])',
].join(', ');

function isElementVisibleForFocus(node, { stopAt = null } = {}) {
  if (!node || (node.nodeType != null && node.nodeType !== 1) || node.hidden || node.disabled) return false;
  for (let cur = node.parentNode; cur && cur !== stopAt; cur = cur.parentNode) {
    if (cur.hidden) return false;
    const tag = String(cur.tagName || '').toUpperCase();
    if (tag === 'DETAILS' && !cur.open && cur.getAttribute?.('open') == null) {
      if (!(String(node.tagName || '').toUpperCase() === 'SUMMARY' && node.parentNode === cur)) {
        return false;
      }
    }
  }
  if (!stopAt && typeof node.closest === 'function') {
    if (node.closest('[hidden]')) return false;
    const closedDetails = node.closest('details:not([open])');
    if (closedDetails && !(String(node.tagName || '').toUpperCase() === 'SUMMARY' && node.parentNode === closedDetails)) {
      return false;
    }
  }
  if (typeof globalThis.getComputedStyle === 'function') {
    const style = globalThis.getComputedStyle(node);
    if (style && (style.display === 'none' || style.visibility === 'hidden')) return false;
  }
  if (typeof node.getClientRects === 'function') {
    try {
      const rects = node.getClientRects();
      if (rects && rects.length === 0) return false;
    } catch {
      // Ignore incomplete test DOM stubs where getClientRects delegates to an unbound getBoundingClientRect.
    }
  }
  return true;
}

function safeFocus(node) {
  if (!node || typeof node.focus !== 'function') return false;
  try {
    node.focus({preventScroll: true});
  } catch {
    try { node.focus(); } catch { return false; }
  }
  return true;
}

export function getFocusableElements(container) {
  if (!container || typeof container.querySelectorAll !== 'function') return [];
  const candidates = [...container.querySelectorAll(FOCUSABLE_SELECTOR)];
  return candidates.filter((node) => {
    const tabIdx = typeof node.getAttribute === 'function' ? node.getAttribute('tabindex') : null;
    if (tabIdx === '-1' || node.tabIndex === -1) return false;
    return isElementVisibleForFocus(node);
  });
}

export function captureFocusOrigin(preferred = null) {
  const active = typeof document !== 'undefined' ? document.activeElement : null;
  for (const candidate of [preferred, active]) {
    if (!candidate || typeof candidate !== 'object') continue;
    const tag = String(candidate.tagName || '').toUpperCase();
    if (tag === 'BODY' || tag === 'HTML') continue;
    if (candidate.isConnected === false) continue;
    if (typeof candidate.focus === 'function') return candidate;
  }
  return null;
}

export function restoreFocus(target, fallback = null, { stopAt = null } = {}) {
  for (const candidate of [target, fallback]) {
    if (!candidate || typeof candidate !== 'object') continue;
    if (candidate.isConnected === false) continue;
    if (!isElementVisibleForFocus(candidate, { stopAt })) continue;
    if (safeFocus(candidate)) return true;
  }
  return false;
}

export function focusSurface(container, {preferred = null} = {}) {
  if (!container) return false;
  if (preferred && container.contains?.(preferred) && !preferred.hidden && !preferred.disabled) {
    if (preferred.tabIndex == null || preferred.tabIndex < 0) {
      if (typeof preferred.getAttribute === 'function' && preferred.getAttribute('tabindex') == null) {
        preferred.tabIndex = -1;
      }
    }
    if (safeFocus(preferred)) return true;
  }
  const focusables = getFocusableElements(container);
  if (focusables.length > 0 && safeFocus(focusables[0])) return true;
  if (typeof container.getAttribute === 'function' && container.getAttribute('tabindex') == null) {
    container.tabIndex = -1;
  }
  return safeFocus(container);
}

export function trapFocus(container) {
  const target = typeof document !== 'undefined' && typeof document.addEventListener === 'function'
    ? document
    : container;
  if (!container || !target || typeof target.addEventListener !== 'function') return () => {};
  const onKeyDown = (event) => {
    if (event.key !== 'Tab' || event.altKey || event.ctrlKey || event.metaKey) return;
    if (container.isConnected === false || container.hidden) return;
    const focusables = getFocusableElements(container);
    if (!focusables.length) {
      event.preventDefault();
      if (typeof container.getAttribute === 'function' && container.getAttribute('tabindex') == null) {
        container.tabIndex = -1;
      }
      safeFocus(container);
      return;
    }
    const first = focusables[0];
    const last = focusables[focusables.length - 1];
    const active = typeof document !== 'undefined' ? document.activeElement : null;
    const inside = active && container.contains?.(active);
    if (event.shiftKey) {
      if (!inside || active === first || active === container) {
        event.preventDefault();
        safeFocus(last);
      }
    } else if (!inside || active === last) {
      event.preventDefault();
      safeFocus(first);
    }
  };
  target.addEventListener('keydown', onKeyDown, true);
  return () => target.removeEventListener?.('keydown', onKeyDown, true);
}
