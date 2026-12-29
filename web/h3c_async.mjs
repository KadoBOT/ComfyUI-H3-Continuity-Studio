// Shared, zero-dependency async action runner, resource controller, and inline status helpers for Studio UI controls.
// Prevents double-click re-entry, manages disabled / aria-busy / temporary busy labels,
// preserves WCAG 2.2 SC 2.5.3 accessible names and keyboard focus, and guarantees cleanup.
import {formatUserError} from './h3c_copy.mjs?v=fd024fecd04d';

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
    loading: status === 'loading',
    ready: status === 'ready',
    hasError: status === 'error',
  });

  const notify = () => {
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
    get loading() {
      return status === 'loading';
    },
    hasLoadedKey(key) {
      return status === 'ready' && loadedKey === key;
    },
    isPendingKey(key) {
      return status === 'loading' && pendingKey === key;
    },
    subscribe(listener) {
      if (typeof listener !== 'function') return () => {};
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    setData(value, {key = loadedKey} = {}) {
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
            isCurrent: () => gen === generation,
          });
          if (gen !== generation) return undefined;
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
          if (gen !== generation) return undefined;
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

/**
 * Render an accessible inline async status message (with role="status") and optional
 * guarded Retry button wired to an async resource controller or callback.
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

  if (role) container.setAttribute?.('role', role);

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

  if (!text && !shouldShowRetry) {
    if (typeof container.replaceChildren === 'function') container.replaceChildren();
    else container.textContent = '';
    if (hiddenWhenEmpty) container.hidden = true;
    return {textEl: null, retryButton: null};
  }

  container.hidden = false;

  const doc = typeof document !== 'undefined' ? document : null;
  if (!doc || typeof doc.createElement !== 'function' || typeof container.replaceChildren !== 'function') {
    container.textContent = text;
    return {textEl: null, retryButton: null};
  }

  const textEl = doc.createElement('span');
  textEl.className = 'h3c-async-status-text';
  textEl.textContent = text;

  if (!shouldShowRetry) {
    container.replaceChildren(textEl);
    return {textEl, retryButton: null};
  }

  const retryButton = doc.createElement('button');
  retryButton.type = 'button';
  retryButton.className = retryButtonClass;
  retryButton.textContent = retryLabel;
  retryButton.addEventListener('click', () => runAsyncAction({button: retryButton, busyLabel}, retryHandler));

  container.replaceChildren(textEl, ' ', retryButton);
  return {textEl, retryButton};
}
