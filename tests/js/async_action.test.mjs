import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createAsyncLock, createAsyncResource, renderAsyncStatus, runAsyncAction} from '../../web/h3c_async.mjs';

function makeButton(label, {ariaLabel = null} = {}) {
  const attrs = new Map();
  if (ariaLabel != null) attrs.set('aria-label', ariaLabel);
  let focusCalls = 0;
  return {
    textContent: label,
    disabled: false,
    isConnected: true,
    getAttribute(name) {
      return attrs.has(name) ? attrs.get(name) : null;
    },
    setAttribute(name, value) {
      attrs.set(name, String(value));
    },
    removeAttribute(name) {
      attrs.delete(name);
    },
    focus() {
      focusCalls += 1;
      if (globalThis.document) globalThis.document.activeElement = this;
    },
    get focusCalls() {
      return focusCalls;
    },
  };
}

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return {promise, resolve, reject};
}

test('createAsyncLock prevents overlapping runs, notifies subscribers, and releases on error', async () => {
  const lock = createAsyncLock();
  const states = [];
  const unsub = lock.subscribe((busy) => states.push(busy));

  const gate = deferred();
  let calls = 0;
  const first = lock.run(async () => {
    calls += 1;
    await gate.promise;
    return 'ok';
  });
  assert.equal(lock.busy, true);

  const second = await lock.run(async () => {
    calls += 1;
    return 'skipped';
  });
  assert.equal(second, undefined);
  assert.equal(calls, 1);

  gate.resolve();
  assert.equal(await first, 'ok');
  assert.equal(lock.busy, false);
  assert.deepEqual(states, [true, false]);

  // Releases cleanly on error
  await assert.rejects(() => lock.run(async () => {
    throw new Error('boom');
  }), /boom/);
  assert.equal(lock.busy, false);
  assert.deepEqual(states, [true, false, true, false]);

  unsub();
});

test('runAsyncAction prevents double-click re-entry, sets disabled/aria-busy/label, and restores in finally', async () => {
  const btn = makeButton('Save checkpoint…');
  const gate = deferred();
  let runs = 0;

  const p1 = runAsyncAction({button: btn, busyLabel: 'Saving…'}, async () => {
    runs += 1;
    await gate.promise;
    return 'saved';
  });

  assert.equal(btn.disabled, true);
  assert.equal(btn.getAttribute('aria-busy'), 'true');
  assert.equal(btn.textContent, 'Saving…');

  // Re-entrant call while in flight is ignored
  const p2 = await runAsyncAction({button: btn, busyLabel: 'Saving…'}, async () => {
    runs += 1;
    return 'duplicate';
  });
  assert.equal(p2, undefined);
  assert.equal(runs, 1);

  gate.resolve();
  assert.equal(await p1, 'saved');
  assert.equal(btn.disabled, false);
  assert.equal(btn.getAttribute('aria-busy'), null);
  assert.equal(btn.textContent, 'Save checkpoint…');

  // Cleanup guaranteed even when task rejects
  await assert.rejects(() => runAsyncAction({button: btn, busyLabel: 'Saving…'}, async () => {
    assert.equal(btn.disabled, true);
    assert.equal(btn.getAttribute('aria-busy'), 'true');
    throw new Error('network failed');
  }), /network failed/);
  assert.equal(btn.disabled, false);
  assert.equal(btn.getAttribute('aria-busy'), null);
  assert.equal(btn.textContent, 'Save checkpoint…');
});

test('runAsyncAction preserves WCAG 2.2 SC 2.5.3 aria-label and restores keyboard focus', async () => {
  const prevDoc = globalThis.document;
  const body = {tagName: 'BODY'};
  const btn = makeButton('Restore', {ariaLabel: 'Restore checkpoint'});
  globalThis.document = {body, activeElement: btn};

  try {
    const gate = deferred();
    const pending = runAsyncAction({button: btn, busyLabel: 'Restoring…'}, async () => {
      assert.equal(btn.textContent, 'Restoring…');
      assert.equal(btn.getAttribute('aria-label'), 'Restoring…');
      // Simulate browser dropping focus to body when button becomes disabled
      globalThis.document.activeElement = body;
      await gate.promise;
    });

    gate.resolve();
    await pending;

    assert.equal(btn.textContent, 'Restore');
    assert.equal(btn.getAttribute('aria-label'), 'Restore checkpoint');
    assert.equal(btn.disabled, false);
    assert.equal(btn.focusCalls, 1);
    assert.equal(globalThis.document.activeElement, btn);
  } finally {
    globalThis.document = prevDoc;
  }
});

test('runAsyncAction coordinates mutually exclusive buttons via shared lock', async () => {
  const lock = createAsyncLock();
  const btnA = makeButton('Duplicate project');
  const btnB = makeButton('Delete story');
  const gate = deferred();
  let callsA = 0;
  let callsB = 0;

  const pendingA = runAsyncAction({button: btnA, busyLabel: 'Duplicating…', lock}, async () => {
    callsA += 1;
    await gate.promise;
  });

  // Conflicting action on btnB is blocked by shared lock
  const resB = await runAsyncAction({button: btnB, busyLabel: 'Deleting…', lock}, async () => {
    callsB += 1;
  });
  assert.equal(resB, undefined);
  assert.equal(callsA, 1);
  assert.equal(callsB, 0);

  gate.resolve();
  await pendingA;

  // After lock releases, btnB can run
  await runAsyncAction({button: btnB, busyLabel: 'Deleting…', lock}, async () => {
    callsB += 1;
  });
  assert.equal(callsB, 1);
});

test('createAsyncResource manages idle/loading/ready/error states, generation checks, no error caching, and retry()', async () => {
  const states = [];
  const firstGate = deferred();
  const secondGate = deferred();
  let attempt = 0;

  const resource = createAsyncResource({
    fallbackError: 'Could not load item.',
    onStateChange: (snap) => states.push(`${snap.status}:${snap.key ?? ''}:${snap.pendingKey ?? ''}`),
    load: async (params) => {
      attempt += 1;
      if (attempt === 1) {
        await firstGate.promise;
        return {id: params.id, value: 'stale'};
      }
      if (attempt === 2) {
        await secondGate.promise;
        const err = new Error('Internal Server Error');
        err.status = 500;
        throw err;
      }
      return {id: params.id, value: 'fresh'};
    },
  });

  assert.equal(resource.status, 'idle');
  assert.equal(resource.hasLoadedKey('k1'), false);

  // Start request 1, then supersede with request 2 before request 1 settles
  const p1 = resource.load({id: 1}, {key: 'k1'});
  assert.equal(resource.status, 'loading');
  assert.equal(resource.isPendingKey('k1'), true);

  const p2 = resource.load({id: 2}, {key: 'k2'});
  assert.equal(resource.isPendingKey('k2'), true);

  // Stale response from request 1 is ignored
  firstGate.resolve();
  assert.equal(await p1, undefined);
  assert.equal(resource.status, 'loading');
  assert.equal(resource.data, null);

  // Request 2 fails -> error is formatted and NOT cached under k2
  secondGate.resolve();
  assert.equal(await p2, undefined);
  assert.equal(resource.status, 'error');
  assert.equal(resource.pendingKey, null);
  assert.equal(resource.hasLoadedKey('k2'), false);
  assert.equal(resource.failedKey, 'k2');
  assert.match(resource.errorMessage, /internal error/i);

  // Explicit retry() re-runs last request and recovers
  const recovered = await resource.retry();
  assert.deepEqual(recovered, {id: 2, value: 'fresh'});
  assert.equal(resource.status, 'ready');
  assert.equal(resource.hasLoadedKey('k2'), true);
  assert.equal(resource.failedKey, null);
  assert.equal(resource.errorMessage, '');

  // Cached hit for valid loaded key k2 does not re-invoke load()
  const cached = await resource.load({id: 2}, {key: 'k2'});
  assert.deepEqual(cached, {id: 2, value: 'fresh'});
  assert.equal(attempt, 3);
  assert.ok(states.includes('loading::k1'));
  assert.ok(states.includes('ready:k2:'));
});

test('createAsyncResource clears pending state when dependency is unavailable', async () => {
  let available = false;
  let calls = 0;
  const resource = createAsyncResource({
    isAvailable: () => available,
    unavailableError: 'Server unavailable.',
    load: async () => {
      calls += 1;
      return 'ok';
    },
  });

  const res = await resource.load(undefined, {key: 'k1'});
  assert.equal(res, undefined);
  assert.equal(calls, 0);
  assert.equal(resource.status, 'error');
  assert.equal(resource.pendingKey, null);
  assert.equal(resource.hasLoadedKey('k1'), false);
  assert.equal(resource.errorMessage, 'Server unavailable.');

  // Once dependency becomes available, retry() succeeds
  available = true;
  const retried = await resource.retry();
  assert.equal(retried, 'ok');
  assert.equal(calls, 1);
  assert.equal(resource.status, 'ready');
  assert.equal(resource.hasLoadedKey('k1'), true);
});

test('renderAsyncStatus sets role="status", formats errors, and wires a guarded Retry button', async () => {
  const prevDoc = globalThis.document;
  const makeNode = (tag) => {
    const attrs = new Map();
    const listeners = new Map();
    const node = {
      tagName: tag.toUpperCase(),
      className: '',
      textContent: '',
      hidden: false,
      disabled: false,
      type: '',
      childNodes: [],
      setAttribute(k, v) { attrs.set(k, String(v)); },
      getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
      removeAttribute(k) { attrs.delete(k); },
      addEventListener(type, fn) {
        if (!listeners.has(type)) listeners.set(type, []);
        listeners.get(type).push(fn);
      },
      replaceChildren(...children) { this.childNodes = children; },
      click() {
        if (this.disabled) return;
        for (const fn of listeners.get('click') ?? []) fn({type: 'click'});
      },
    };
    return node;
  };
  globalThis.document = {createElement: makeNode, body: makeNode('body'), activeElement: null};

  try {
    const container = makeNode('div');
    const retryGate = deferred();
    let retries = 0;
    const {textEl, retryButton} = renderAsyncStatus(container, {
      error: new TypeError('Failed to fetch'),
      onRetry: async () => {
        retries += 1;
        await retryGate.promise;
      },
    });

    assert.equal(container.getAttribute('role'), null);
    assert.equal(textEl.getAttribute('role'), 'status');
    assert.equal(container.hidden, false);
    assert.match(textEl.textContent, /Could not reach the ComfyUI server/);
    assert.ok(retryButton);
    assert.equal(retryButton.textContent, 'Retry');

    // Double-clicking Retry only triggers one retry call while in flight
    retryButton.click();
    retryButton.click();
    assert.equal(retries, 1);
    assert.equal(retryButton.disabled, true);
    assert.equal(retryButton.getAttribute('aria-busy'), 'true');
    assert.equal(retryButton.textContent, 'Retrying…');

    retryGate.resolve();
    await new Promise((r) => setTimeout(r, 0));
    assert.equal(retryButton.disabled, false);
    assert.equal(retryButton.textContent, 'Retry');

    // Clearing status hides the container
    renderAsyncStatus(container, {message: ''});
    assert.equal(container.hidden, true);
    assert.equal(container.childNodes.length, 0);
  } finally {
    globalThis.document = prevDoc;
  }
});

test('createAsyncResource exposes generation/isCurrent, invalidate(), and silent destroy()', async () => {
  const notifications = [];
  const gate1 = deferred();
  const gate2 = deferred();
  let calls = 0;

  const resource = createAsyncResource({
    onStateChange: (snap) => notifications.push(`${snap.status}:${snap.generation}`),
    load: async (id) => {
      calls += 1;
      if (calls === 1) {
        await gate1.promise;
        return {id, v: 1};
      }
      await gate2.promise;
      return {id, v: 2};
    },
  });

  const p1 = resource.load('a', {key: 'a'});
  const g1 = resource.generation;
  assert.equal(resource.isCurrent(g1), true);

  // invalidate() bumps generation without notifying and cancels in-flight p1
  const countBeforeInvalidate = notifications.length;
  resource.invalidate();
  assert.equal(notifications.length, countBeforeInvalidate);
  assert.equal(resource.isCurrent(g1), false);

  gate1.resolve();
  assert.equal(await p1, undefined);
  assert.equal(notifications.length, countBeforeInvalidate);
  assert.equal(resource.data, null);

  // Start a second load, then silently destroy() before it settles
  const p2 = resource.load('b', {key: 'b'});
  const g2 = resource.generation;
  const subEvents = [];
  resource.subscribe((snap) => subEvents.push(snap.status));
  const countBeforeDestroy = notifications.length;

  resource.destroy();
  assert.equal(resource.destroyed, true);
  assert.equal(resource.isCurrent(g2), false);
  assert.equal(notifications.length, countBeforeDestroy, 'destroy() must be silent');
  assert.equal(subEvents.length, 0);

  gate2.resolve();
  assert.equal(await p2, undefined);
  assert.equal(notifications.length, countBeforeDestroy);
  assert.equal(subEvents.length, 0);

  // Subsequent load() and retry() after destroy() are no-ops
  assert.equal(await resource.load('c', {key: 'c'}), undefined);
  assert.equal(await resource.retry(), undefined);
  assert.equal(calls, 2);
});

test('renderAsyncStatus patches nodes in place, preserves Retry focus on re-renders and repeat failures, and supports role="alert"', async () => {
  const prevDoc = globalThis.document;
  const makeNode = (tag) => {
    const attrs = new Map();
    const listeners = new Map();
    const node = {
      tagName: tag.toUpperCase(),
      className: '',
      textContent: '',
      hidden: false,
      disabled: false,
      isConnected: true,
      type: '',
      childNodes: [],
      replaceCount: 0,
      focusCalls: 0,
      setAttribute(k, v) { attrs.set(k, String(v)); },
      getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
      removeAttribute(k) { attrs.delete(k); },
      addEventListener(type, fn) {
        if (!listeners.has(type)) listeners.set(type, []);
        listeners.get(type).push(fn);
      },
      replaceChildren(...children) {
        this.replaceCount += 1;
        this.childNodes = children;
      },
      focus() {
        this.focusCalls += 1;
        globalThis.document.activeElement = this;
      },
      click() {
        if (this.disabled) return;
        for (const fn of listeners.get('click') ?? []) fn({type: 'click'});
      },
    };
    return node;
  };
  const body = makeNode('body');
  globalThis.document = {createElement: makeNode, body, activeElement: body};

  try {
    const container = makeNode('div');
    let retryGate = null;
    const onRetry = async () => {
      // Simulate consumer showing loading state (detaching Retry) then failing again
      renderAsyncStatus(container, {message: 'Loading…', showRetry: false});
      globalThis.document.activeElement = body;
      await retryGate.promise;
      renderAsyncStatus(container, {message: 'Still failing.', showRetry: true, onRetry});
    };

    const first = renderAsyncStatus(container, {message: 'Failed once.', showRetry: true, onRetry});
    assert.equal(container.replaceCount, 1);
    first.retryButton.focus();
    assert.equal(globalThis.document.activeElement, first.retryButton);

    // Unrelated re-render with unchanged/updated error updates in place without detaching Retry
    const second = renderAsyncStatus(container, {message: 'Failed once.', showRetry: true, onRetry});
    assert.equal(second.textEl, first.textEl);
    assert.equal(second.retryButton, first.retryButton);
    assert.equal(container.replaceCount, 1, 'unrelated re-render must not call replaceChildren');
    assert.equal(globalThis.document.activeElement, first.retryButton);

    // Clicking focused Retry -> loading -> repeat failure restores focus to the Retry button
    retryGate = deferred();
    first.retryButton.click();
    assert.equal(first.retryButton.disabled, true);
    retryGate.resolve();
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));

    assert.equal(first.retryButton.disabled, false);
    assert.equal(globalThis.document.activeElement, first.retryButton, 'focus must return to Retry button after repeat failure');

    // role="alert" is placed on textEl only, not container
    const alertRes = renderAsyncStatus(container, {message: 'Save failed.', showRetry: false, role: 'alert'});
    assert.equal(container.getAttribute('role'), null);
    assert.equal(alertRes.textEl.getAttribute('role'), 'alert');
  } finally {
    globalThis.document = prevDoc;
  }
});
