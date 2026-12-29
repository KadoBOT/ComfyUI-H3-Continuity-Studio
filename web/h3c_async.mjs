// Shared, zero-dependency async action runner, resource controller, and inline status helpers for Studio UI controls.
// Prevents double-click re-entry, manages disabled / aria-busy / temporary busy labels,
// preserves WCAG 2.2 SC 2.5.3 accessible names and keyboard focus, and guarantees cleanup.
import {formatUserError} from './h3c_copy.mjs?v=241e5d5ec826';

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

/**
 * Create a shared async resource controller managing idle/loading/ready/error states,
 * request generation checks, dependency availability checks, and explicit retry().
 * Error results are never cached under a valid request key.
 */
export function createAsyncResource(options = {}) {
  const {
    load: defaultLoad = null,
    isAvailable = null,
    unavailableError = '',
    initialData = null,
    fallbackError: defaultFallbackError = 'Something went wrong. Please try again.',
    onStateChange = null,
  } = options ?? {};

  let status = 'idle';
  let data = initialData;
  let error = null;
  let errorMessage = '';
  let loadedKey = null;
  let pendingKey = null;
  let failedKey = null;
  let generation = 0;
  let destroyed = false;
  let inFlightPromise = null;
  let lastRequest = {params: undefined, key: null, fallbackError: defaultFallbackError, loadFn: null};
  const listeners = new Set();

  const snapshot = () => ({
    status,
    data,
    error,
    errorMessage,
    key: loadedKey,
    pendingKey,
    failedKey,
    generation,
    loading: status === 'loading',
    ready: status === 'ready',
    hasError: status === 'error',
  });

  const notify = () => {
    if (destroyed) return;
    const snap = snapshot();
    if (typeof onStateChange === 'function') {
      try {
        onStateChange(snap);
      } catch {
        // Never allow a UI listener failure to break async resource state updates.
      }
    }
    for (const listener of [...listeners]) {
      try {
        listener(snap);
      } catch {
        // Ignore subscriber errors during notification.
      }
    }
  };

  const controller = {
    get state() {
      return snapshot();
    },
    get status() {
      return status;
    },
    get data() {
      return data;
    },
    get error() {
      return error;
    },
    get errorMessage() {
      return errorMessage;
    },
    get key() {
      return loadedKey;
    },
    get pendingKey() {
      return pendingKey;
    },
    get failedKey() {
      return failedKey;
    },
    get generation() {
      return generation;
    },
    get loading() {
      return status === 'loading';
    },
    get destroyed() {
      return destroyed;
    },
    isCurrent(gen) {
      return !destroyed && gen === generation;
    },
    hasLoadedKey(key) {
      return status === 'ready' && loadedKey === key;
    },
    isPendingKey(key) {
      return status === 'loading' && pendingKey === key;
    },
    subscribe(listener) {
      if (destroyed || typeof listener !== 'function') return () => {};
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    invalidate() {
      generation += 1;
      inFlightPromise = null;
      pendingKey = null;
      if (status === 'loading') {
        status = loadedKey != null ? 'ready' : 'idle';
      }
    },
    destroy() {
      destroyed = true;
      generation += 1;
      inFlightPromise = null;
      pendingKey = null;
      listeners.clear();
      lastRequest = {params: undefined, key: null, fallbackError: defaultFallbackError, loadFn: null};
    },
    setData(value, {key = loadedKey} = {}) {
      if (destroyed) return value;
      generation += 1;
      inFlightPromise = null;
      status = 'ready';
      data = value;
      loadedKey = key ?? null;
      pendingKey = null;
      failedKey = null;
      error = null;
      errorMessage = '';
      notify();
      return value;
    },
    reset({clearData = false} = {}) {
      if (destroyed) return;
      generation += 1;
      inFlightPromise = null;
      status = 'idle';
      if (clearData) data = initialData;
      loadedKey = null;
      pendingKey = null;
      failedKey = null;
      error = null;
      errorMessage = '';
      notify();
    },
    async load(params, opts = {}) {
      if (destroyed) return undefined;
      const {
        key = null,
        force = false,
        fallbackError = defaultFallbackError,
        load: overrideLoad = null,
        rethrow = false,
      } = opts ?? {};
      const loadFn = typeof overrideLoad === 'function' ? overrideLoad : defaultLoad;
      lastRequest = {params, key, fallbackError, loadFn};

      if (key != null && !force) {
        if (status === 'ready' && loadedKey === key) return data;
        if (status === 'loading' && pendingKey === key && inFlightPromise) return inFlightPromise;
      }

      if ((typeof isAvailable === 'function' && !isAvailable()) || typeof loadFn !== 'function') {
        generation += 1;
        inFlightPromise = null;
        pendingKey = null;
        if (unavailableError) {
          status = 'error';
          error = new Error(unavailableError);
          errorMessage = formatUserError(unavailableError, fallbackError);
          failedKey = key ?? null;
          if (key != null && loadedKey === key) loadedKey = null;
        } else {
          status = 'idle';
          error = null;
          errorMessage = '';
          failedKey = null;
        }
        notify();
        return undefined;
      }

      const gen = ++generation;
      status = 'loading';
      pendingKey = key ?? null;
      failedKey = null;
      error = null;
      errorMessage = '';
      notify();

      const run = (async () => {
        try {
          const result = await loadFn(params, {
            key,
            generation: gen,
            isCurrent: () => !destroyed && gen === generation,
          });
          if (destroyed || gen !== generation) return undefined;
          status = 'ready';
          data = result;
          loadedKey = key ?? null;
          pendingKey = null;
          failedKey = null;
          error = null;
          errorMessage = '';
          inFlightPromise = null;
          notify();
          return result;
        } catch (err) {
          if (destroyed || gen !== generation) return undefined;
          status = 'error';
          pendingKey = null;
          failedKey = key ?? null;
          if (key != null && loadedKey === key) loadedKey = null;
          error = err;
          errorMessage = formatUserError(err, fallbackError);
          inFlightPromise = null;
          notify();
          if (rethrow) throw err;
          return undefined;
        }
      })();

      inFlightPromise = run;
      return run;
    },
    async retry(opts = {}) {
      if (destroyed) return undefined;
      return controller.load(lastRequest.params, {
        key: lastRequest.key,
        fallbackError: lastRequest.fallbackError,
        load: lastRequest.loadFn,
        ...opts,
        force: true,
      });
    },
  };

  return controller;
}

const statusStateMap = new WeakMap();

/**
 * Render an accessible inline async status message (with live-region role on the text node,
 * kept separate from the optional guarded Retry button) and update existing DOM nodes in place
 * so keyboard focus on the Retry button is preserved across re-renders and repeat failures.
 */
export function renderAsyncStatus(container, options = {}) {
  if (!container) return {textEl: null, retryButton: null};
  const {
    message = '',
    error = null,
    fallbackError = 'Something went wrong. Please try again.',
    prefix = '',
    resource = null,
    onRetry = null,
    showRetry = null,
    retryLabel = 'Retry',
    busyLabel = 'Retrying…',
    retryButtonClass = 'h3ct-button h3c-async-retry',
    role = 'status',
    hiddenWhenEmpty = true,
  } = options ?? {};

  let text = String(message ?? '').trim();
  if (!text && error != null && error !== '') {
    const formatted = formatUserError(error, fallbackError);
    text = prefix ? `${prefix}${formatted}` : formatted;
  } else if (!text && resource?.status === 'error') {
    const formatted = resource.errorMessage || formatUserError(resource.error, fallbackError);
    text = prefix ? `${prefix}${formatted}` : formatted;
  }

  const retryHandler = typeof onRetry === 'function'
    ? onRetry
    : (typeof resource?.retry === 'function' ? () => resource.retry() : null);
  const shouldShowRetry = Boolean(
    retryHandler && (showRetry === true || (showRetry === null && (error != null || resource?.status === 'error'))),
  );

  const doc = typeof document !== 'undefined' ? document : null;
  if (!doc || typeof doc.createElement !== 'function' || typeof container.replaceChildren !== 'function') {
    if (role) container.setAttribute?.('role', role);
    if (!text && !shouldShowRetry) {
      container.textContent = '';
      if (hiddenWhenEmpty) container.hidden = true;
      return {textEl: null, retryButton: null};
    }
    container.hidden = false;
    container.textContent = text;
    return {textEl: null, retryButton: null};
  }

  // Keep the live-region role strictly on the text node, separate from the Retry button.
  container.removeAttribute?.('role');

  let state = statusStateMap.get(container);
  if (!state) {
    state = {
      textEl: null,
      retryButton: null,
      retryHandler: null,
      busyLabel,
      retryVisible: false,
      retryInitiatedWithFocus: false,
    };
    statusStateMap.set(container, state);
  }

  const hasChild = (node) => (
    node != null
    && (Array.isArray(container.childNodes) ? container.childNodes.includes(node) : node.parentNode === container)
  );

  if (!text && !shouldShowRetry) {
    state.retryVisible = false;
    if ((container.childNodes?.length ?? 0) > 0) {
      container.replaceChildren();
    }
    if (hiddenWhenEmpty) container.hidden = true;
    return {textEl: null, retryButton: null};
  }

  container.hidden = false;

  if (!state.textEl) {
    state.textEl = doc.createElement('span');
    state.textEl.className = 'h3c-async-status-text';
  }
  const textEl = state.textEl;
  if (role) textEl.setAttribute?.('role', role);
  else textEl.removeAttribute?.('role');
  if (textEl.textContent !== text) textEl.textContent = text;

  if (!shouldShowRetry) {
    state.retryVisible = false;
    if (!hasChild(textEl) || hasChild(state.retryButton) || (container.childNodes?.length ?? 0) !== 1) {
      container.replaceChildren(textEl);
    }
    return {textEl, retryButton: null};
  }

  state.retryHandler = retryHandler;
  state.busyLabel = busyLabel;

  if (!state.retryButton) {
    const retryButton = doc.createElement('button');
    retryButton.type = 'button';
    retryButton.addEventListener('click', async () => {
      const currentDoc = typeof document !== 'undefined' ? document : null;
      const wasFocused = Boolean(currentDoc && currentDoc.activeElement === retryButton);
      state.retryInitiatedWithFocus = wasFocused;
      try {
        await runAsyncAction({button: retryButton, busyLabel: state.busyLabel}, () => state.retryHandler?.());
      } finally {
        const shouldRestore = state.retryInitiatedWithFocus;
        state.retryInitiatedWithFocus = false;
        if (
          shouldRestore
          && state.retryVisible
          && hasChild(retryButton)
          && !retryButton.disabled
          && retryButton.isConnected !== false
          && currentDoc
          && (currentDoc.activeElement == null || currentDoc.activeElement === currentDoc.body)
        ) {
          retryButton.focus?.();
        }
      }
    });
    state.retryButton = retryButton;
  }

  const retryButton = state.retryButton;
  const wasRetryFocused = Boolean(doc.activeElement === retryButton);
  if (retryButton.className !== retryButtonClass) retryButton.className = retryButtonClass;
  if (!activeButtons.has(retryButton) && retryButton.textContent !== retryLabel) {
    retryButton.textContent = retryLabel;
  }
  state.retryVisible = true;

  if (!hasChild(textEl) || !hasChild(retryButton)) {
    container.replaceChildren(textEl, ' ', retryButton);
    if (
      (wasRetryFocused || state.retryInitiatedWithFocus)
      && !retryButton.disabled
      && retryButton.isConnected !== false
      && (doc.activeElement == null || doc.activeElement === doc.body)
    ) {
      retryButton.focus?.();
    }
  }

  return {textEl, retryButton};
}
