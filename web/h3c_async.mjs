// Shared, zero-dependency async action runner and coordination lock for Studio UI controls.
// Prevents double-click re-entry, manages disabled / aria-busy / temporary busy labels,
// preserves WCAG 2.2 SC 2.5.3 accessible names and keyboard focus, and guarantees cleanup.

const activeButtons = new WeakSet();

/**
 * Create a lightweight coordination lock for mutually exclusive async actions.
 * Listeners subscribed via `subscribe(fn)` are notified whenever `busy` changes.
 */
export function createAsyncLock() {
  let busy = false;
  const listeners = new Set();

  const notify = () => {
    for (const listener of [...listeners]) {
      try {
        listener(busy);
      } catch {
        // Never allow a UI sync listener error to break lock cleanup.
      }
    }
  };

  return {
    get busy() {
      return busy;
    },
    subscribe(listener) {
      if (typeof listener !== 'function') return () => {};
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    async run(fn) {
      if (busy) return undefined;
      busy = true;
      notify();
      try {
        return await fn();
      } finally {
        busy = false;
        notify();
      }
    },
  };
}

/**
 * Run an async UI action with re-entry protection, busy state feedback, and guaranteed cleanup.
 *
 * @param {object} options
 * @param {HTMLElement|null} [options.button] - Button element to guard and annotate.
 * @param {string|null} [options.busyLabel] - Temporary visible label while running.
 * @param {ReturnType<typeof createAsyncLock>|null} [options.lock] - Optional shared lock for mutually exclusive actions.
 * @param {(busy: boolean) => void} [options.onBusyChange] - Optional callback invoked on busy enter/exit.
 * @param {() => any} fn - Async action callback.
 */
export async function runAsyncAction(options = {}, fn = null) {
  const opts = typeof options === 'function' ? {} : (options ?? {});
  const task = typeof options === 'function' ? options : fn;
  if (typeof task !== 'function') return undefined;

  const {
    button = null,
    busyLabel = null,
    lock = null,
    onBusyChange = null,
  } = opts;

  if (lock?.busy) return undefined;
  if (button && (activeButtons.has(button) || button.disabled || button.getAttribute?.('aria-busy') === 'true')) {
    return undefined;
  }

  const doc = typeof document !== 'undefined' ? document : null;
  const wasFocused = Boolean(button && doc && doc.activeElement === button);
  const prevDisabled = button ? Boolean(button.disabled) : false;
  const prevBusy = button?.getAttribute?.('aria-busy') ?? null;
  const prevText = button && busyLabel != null ? button.textContent : null;
  const hadAriaLabel = Boolean(button && busyLabel != null && button.getAttribute?.('aria-label') != null);
  const prevAriaLabel = hadAriaLabel ? button.getAttribute('aria-label') : null;

  if (button) {
    activeButtons.add(button);
    button.disabled = true;
    button.setAttribute?.('aria-busy', 'true');
    if (busyLabel != null) {
      button.textContent = busyLabel;
      // Preserve WCAG 2.2 SC 2.5.3 (Label in Name) when an explicit aria-label is present.
      if (hadAriaLabel) button.setAttribute?.('aria-label', busyLabel);
    }
  }

  const execute = async () => {
    onBusyChange?.(true);
    return await task();
  };

  let busyNotified = false;
  try {
    if (lock) {
      return await lock.run(() => {
        busyNotified = true;
        return execute();
      });
    }
    busyNotified = true;
    return await execute();
  } finally {
    if (button) {
      activeButtons.delete(button);
      if (busyLabel != null && prevText !== null) {
        button.textContent = prevText;
      }
      if (hadAriaLabel) {
        button.setAttribute?.('aria-label', prevAriaLabel);
      }
      if (prevBusy === null) {
        button.removeAttribute?.('aria-busy');
      } else {
        button.setAttribute?.('aria-busy', prevBusy);
      }
      if (!lock?.busy) {
        button.disabled = prevDisabled;
      }
    }
    if (busyNotified) {
      onBusyChange?.(false);
    }
    if (
      button
      && wasFocused
      && !button.disabled
      && button.isConnected !== false
      && doc
      && (doc.activeElement == null || doc.activeElement === doc.body)
    ) {
      button.focus?.();
    }
  }
}
