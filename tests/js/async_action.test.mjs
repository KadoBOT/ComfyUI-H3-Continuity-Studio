import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createAsyncLock, runAsyncAction} from '../../web/h3c_async.mjs';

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
