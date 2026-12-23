import assert from 'node:assert/strict';
import test from 'node:test';
import {installDom, findAll, buttonNamed} from './fake_dom.mjs';
import {buildRunRequest} from '../../web/h3c_timeline_editor.mjs';
import {resolveBatchSteps, openBatchRenderDialog} from '../../web/h3c_batch_render.mjs';

function setupDialogDom() {
  installDom();
  const body = document.createElement('body');
  document.body = body;
  const proto = Object.getPrototypeOf(body);
  proto.showModal ??= function showModal() { this.open = true; };
  proto.close ??= function close(value) {
    if (value !== undefined) this.returnValue = String(value);
    if (!this.open) return;
    this.open = false;
    this.dispatchEvent({type: 'close', bubbles: false, preventDefault() {}, stopPropagation() {}});
  };
  proto.focus ??= function focus() { document.activeElement = this; };
  return body;
}

function baseBox(overrides = {}) {
  return {
    id: 'b1',
    number: 1,
    status: 'done',
    reason: '',
    deferred: false,
    following_id: null,
    incompatible_rebuild: false,
    incompatible_reason: '',
    required_continuations: [],
    upstream_prerequisites: [],
    memory_loop_dependents: [],
    ...overrides,
  };
}

function makePlan({order, boxes, layers = [], bridges = [], outdated = null, unrenderedCount = null}) {
  const boxMeta = Object.fromEntries(boxes.map((box) => [box.id, baseBox(box)]));
  const outdatedItems = outdated ?? [
    ...order
      .filter((id) => boxMeta[id]?.status === 'outdated')
      .map((id) => ({
        key: `box:${id}`,
        kind: 'box',
        id,
        number: boxMeta[id].number,
        label: `Clip ${boxMeta[id].number}`,
        reason: boxMeta[id].reason,
        deferred: Boolean(boxMeta[id].deferred),
      })),
    ...layers
      .filter((layer) => layer.status === 'outdated')
      .map((layer) => ({
        key: `layer:${layer.id}`,
        kind: 'layer',
        id: layer.id,
        box_id: layer.box_id,
        box_number: layer.box_number,
        label: `Clip ${layer.box_number} · Video ${layer.label}`,
        reason: layer.reason ?? '',
        deferred: false,
      })),
  ];
  const computedUnrendered = unrenderedCount ?? (
    boxes.filter((b) => b.status === 'pending').length
    + layers.filter((l) => ['pending', 'waiting', 'next'].includes(l.status)).length
    + bridges.filter((b) => b.can_auto_render).length
  );
  return {
    ok: true,
    order,
    unrendered_count: computedUnrendered,
    outdated_items: outdatedItems,
    box_meta: boxMeta,
    layers_meta: layers,
    bridges_meta: bridges,
  };
}

test('buildRunRequest emits unfreeze_ending only when unfreezeEnding is truthy', () => {
  assert.deepEqual(
    buildRunRequest({box: 2, unfreezeEnding: true}),
    {render_box: 2, unfreeze_ending: true},
  );
  assert.equal('unfreeze_ending' in buildRunRequest({box: 2, unfreezeEnding: false}), false);
  assert.equal('unfreeze_ending' in buildRunRequest({box: 2}), false);
});

test('resolveBatchSteps preserves compatible continuing clip and sets unfreeze_ending when both are queued', () => {
  const plan = makePlan({
    order: ['b1', 'b2', 'b3'],
    boxes: [
      {id: 'b1', number: 1, status: 'outdated', reason: 'Prompt changed', following_id: 'b2'},
      {id: 'b2', number: 2, status: 'done', following_id: 'b3'},
      {id: 'b3', number: 3, status: 'done'},
    ],
  });

  const onlyB1 = resolveBatchSteps(plan, new Set(['box:b1']));
  assert.equal(onlyB1.steps.length, 1);
  assert.equal(onlyB1.steps[0].id, 'b1');
  assert.equal(onlyB1.steps[0].unfreeze_ending, false);
  assert.equal(onlyB1.steps[0].defer_full_video, false);
  assert.deepEqual(onlyB1.locked_required, {});

  // When continuing follower is also outdated and checked, earlier clip gets unfreeze_ending: true.
  plan.box_meta.b2.status = 'outdated';
  plan.box_meta.b2.reason = 'Seed changed';
  const both = resolveBatchSteps(plan, new Set(['box:b1', 'box:b2']));
  assert.deepEqual(both.steps.map((s) => [s.id, s.unfreeze_ending, s.defer_full_video]), [
    ['b1', true, true],
    ['b2', false, false],
  ]);
});

test('resolveBatchSteps locks only the immediate incompatible continuation and unlocks when parent is unchecked', () => {
  const plan = makePlan({
    order: ['b1', 'b2', 'b3'],
    boxes: [
      {
        id: 'b1', number: 1, status: 'outdated', reason: 'Length changed',
        following_id: 'b2', incompatible_rebuild: true,
        incompatible_reason: 'Overlap changed', required_continuations: ['b2'],
      },
      {id: 'b2', number: 2, status: 'outdated', reason: 'Stale', following_id: 'b3'},
      {id: 'b3', number: 3, status: 'done'},
    ],
  });

  const withB1 = resolveBatchSteps(plan, new Set(['box:b1', 'box:b2']));
  assert.equal(withB1.locked_required.b2.direction, 'downstream');
  assert.equal(withB1.locked_required.b2.caused_by_id, 'b1');
  assert.equal(withB1.locked_required.b2.by_unrendered, false);
  assert.deepEqual(withB1.locked_required.b2.mutual_group, []);
  assert.equal(withB1.locked_required.b3, undefined, 'compatible Clip 3 must stay untouched');
  assert.deepEqual(withB1.steps.map((s) => s.id), ['b1', 'b2']);

  const withoutB1 = resolveBatchSteps(plan, new Set(['box:b2']));
  assert.deepEqual(withoutB1.locked_required, {});
  assert.deepEqual(withoutB1.steps.map((s) => s.id), ['b2']);
});

test('resolveBatchSteps avoids lock deadlock for outdated chain and blocks skip_outdated when pending depends on chain', () => {
  const plan = makePlan({
    order: ['b1', 'b2'],
    boxes: [
      {id: 'b1', number: 1, status: 'outdated', reason: 'Resolution changed', following_id: 'b2'},
      {
        id: 'b2', number: 2, status: 'outdated', reason: 'Old res',
        upstream_prerequisites: [{id: 'b1', number: 1, reason: 'Resolution changed'}],
      },
    ],
  });

  const both = resolveBatchSteps(plan, new Set(['box:b1', 'box:b2']));
  assert.equal(both.locked_required.b1.caused_by_number, 2);
  assert.equal(both.locked_required.b1.by_unrendered, false);
  assert.equal(both.locked_required.b2, undefined);

  const onlyB1 = resolveBatchSteps(plan, new Set(['box:b1']));
  assert.deepEqual(onlyB1.locked_required, {});
  assert.deepEqual(onlyB1.steps.map((s) => s.id), ['b1']);

  const cleared = resolveBatchSteps(plan, new Set());
  assert.deepEqual(cleared.locked_required, {});
  assert.deepEqual(cleared.steps, []);
  assert.equal(cleared.skip_outdated_blocked.blocked, false);

  // Add pending Clip 3 depending on Clip 2 -> Clip 1.
  const planWithPending = makePlan({
    order: ['b1', 'b2', 'b3'],
    boxes: [
      {id: 'b1', number: 1, status: 'outdated', reason: 'Resolution changed', following_id: 'b2'},
      {
        id: 'b2', number: 2, status: 'outdated', reason: 'Old res', following_id: 'b3',
        upstream_prerequisites: [{id: 'b1', number: 1, reason: 'Resolution changed'}],
      },
      {
        id: 'b3', number: 3, status: 'pending',
        upstream_prerequisites: [{id: 'b2', number: 2, reason: 'Resolution changed'}],
      },
    ],
  });

  const clearedWithPending = resolveBatchSteps(planWithPending, new Set());
  assert.equal(clearedWithPending.locked_required.b1.by_unrendered, true);
  assert.equal(clearedWithPending.locked_required.b2.by_unrendered, true);
  assert.equal(clearedWithPending.skip_outdated_blocked.blocked, true);
  assert.deepEqual(clearedWithPending.skip_outdated_blocked.blockers.map((b) => b.id), ['b1', 'b2']);
  assert.deepEqual(clearedWithPending.steps.map((s) => [s.id, s.defer_full_video]), [
    ['b1', true],
    ['b2', true],
    ['b3', false],
  ]);
});

test('resolveBatchSteps emits mutual_group for mutual hard-dependency cycle when unrendered is 0', () => {
  const plan = makePlan({
    order: ['b1', 'b2'],
    boxes: [
      {
        id: 'b1', number: 1, status: 'outdated', reason: 'Length changed',
        following_id: 'b2', incompatible_rebuild: true,
        incompatible_reason: 'Overlap changed', required_continuations: ['b2'],
      },
      {
        id: 'b2', number: 2, status: 'outdated', reason: 'Old res',
        upstream_prerequisites: [{id: 'b1', number: 1, reason: 'Resolution changed'}],
      },
    ],
  });

  const both = resolveBatchSteps(plan, new Set(['box:b1', 'box:b2']));
  assert.equal(both.locked_required.b1.by_unrendered, false);
  assert.equal(both.locked_required.b2.by_unrendered, false);
  assert.deepEqual(both.locked_required.b1.mutual_group, ['b1', 'b2']);
  assert.deepEqual(both.locked_required.b2.mutual_group, ['b1', 'b2']);
});

test('resolveBatchSteps unchecking all outdated items keeps only unrendered steps with zero unfreeze_ending flags', () => {
  const plan = makePlan({
    order: ['b1', 'b2', 'b3'],
    boxes: [
      {id: 'b1', number: 1, status: 'outdated', reason: 'Prompt changed', following_id: 'b2'},
      {id: 'b2', number: 2, status: 'done'},
      {id: 'b3', number: 3, status: 'pending'},
    ],
    layers: [
      {id: 'l1', box_id: 'b2', box_number: 2, label: '2.2', status: 'pending', reason: ''},
    ],
    bridges: [
      {id: 'b2', number: 2, prev_id: 'b1', mode: 'insert', status: 'pending', can_auto_render: true, is_replacement: false, has_selected_candidate: false},
    ],
  });

  const resolved = resolveBatchSteps(plan, new Set());
  assert.equal(resolved.unrendered_step_count, 3);
  assert.deepEqual(resolved.steps.map((s) => [s.kind, s.id, s.role, s.defer_full_video]), [
    ['layer', 'l1', 'unrendered', true],
    ['box', 'b3', 'unrendered', true],
    ['bridge', 'b2', 'unrendered', false],
  ]);
  assert.equal(resolved.steps.filter((s) => s.kind === 'box').every((s) => s.unfreeze_ending === false), true);
});

test('resolveBatchSteps auto-pulls done soft dependents and emits soft_warnings for unchecked outdated ones', () => {
  const plan = makePlan({
    order: ['b1', 'b2', 'b3'],
    boxes: [
      {
        id: 'b1', number: 1, status: 'outdated', reason: 'Prompt changed',
        memory_loop_dependents: [
          {id: 'b2', number: 2, kind: 'memory', reason: 'Uses visual memory from Clip 1'},
          {id: 'b3', number: 3, kind: 'loop', reason: 'Loops to Clip 1'},
        ],
      },
      {id: 'b2', number: 2, status: 'done'},
      {id: 'b3', number: 3, status: 'outdated', reason: 'Loop outdated'},
    ],
  });

  const resolved = resolveBatchSteps(plan, new Set(['box:b1']));
  assert.equal(resolved.locked_required.b2, undefined);
  assert.equal(resolved.locked_required.b3, undefined);
  assert.equal(resolved.auto_dependents.b2.caused_by_id, 'b1');
  assert.equal(resolved.auto_dependents.b2.kind, 'memory');
  assert.equal(resolved.soft_warnings.b3.caused_by_number, 1);
  assert.match(resolved.soft_warnings.b3.message, /May remain outdated after Clip 1 re-renders/);
  assert.deepEqual(resolved.steps.map((s) => [s.id, s.role, s.defer_full_video]), [
    ['b1', 'outdated', true],
    ['b2', 'forced', false],
  ]);
});

test('openBatchRenderDialog renders badges, sub-rows, notices, live order updates, and resolves render', async () => {
  const body = setupDialogDom();
  const opener = document.createElement('button');
  body.append(opener);
  opener.focus();

  const plan = makePlan({
    order: ['b1', 'b2', 'b3', 'b4', 'b5'],
    boxes: [
      {
        id: 'b1', number: 1, status: 'outdated', reason: 'Prompt changed', deferred: true,
        following_id: 'b2', incompatible_rebuild: true,
        incompatible_reason: 'Overlap changed', required_continuations: ['b2'],
        memory_loop_dependents: [
          {id: 'b3', number: 3, kind: 'loop', reason: 'Loops to Clip 1'},
          {id: 'b4', number: 4, kind: 'memory', reason: 'Uses visual memory from Clip 1'},
        ],
      },
      {id: 'b2', number: 2, status: 'done'},
      {id: 'b3', number: 3, status: 'done'},
      {id: 'b4', number: 4, status: 'outdated', reason: 'Memory stale'},
      {id: 'b5', number: 5, status: 'pending'},
    ],
    bridges: [
      {id: 'b2', number: 2, prev_id: 'b1', mode: 'replace', status: 'done', can_auto_render: false, is_replacement: true, has_selected_candidate: true},
    ],
  });

  const promise = openBatchRenderDialog({plan, mount: body, opener});
  const dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  assert.ok(dialog);
  assert.equal(dialog.open, true);
  assert.match(dialog.textContent, /Include outdated clips in this batch\?/);
  assert.match(dialog.textContent, /Overlap checked on run/);
  assert.match(dialog.textContent, /Also rebuilds Clip 2/);
  assert.match(dialog.textContent, /Also updates Clip 3/);
  assert.match(dialog.textContent, /Replacement bridge/i);

  const checkboxes = findAll(dialog, (n) => n.tagName === 'INPUT' && n.attributes.get('type') === 'checkbox');
  assert.equal(checkboxes.length, 2);
  assert.equal(checkboxes.every((cb) => cb.checked), true);
  assert.ok(buttonNamed(dialog, 'Render 5 in order'));
  assert.ok(buttonNamed(dialog, 'Skip outdated (1)'));

  // Uncheck Clip 4 (soft outdated dependent) -> live updates order, button count, and shows soft warning hint.
  checkboxes[1].checked = false;
  checkboxes[1].fire('change');
  assert.ok(buttonNamed(dialog, 'Render 4 in order'));
  assert.match(dialog.textContent, /May remain outdated after Clip 1 re-renders/);

  // Confirm primary button.
  buttonNamed(dialog, 'Render 4 in order').click();
  const result = await promise;
  assert.equal(result.action, 'render');
  assert.deepEqual(result.steps.map((s) => s.id), ['b1', 'b2', 'b3', 'b5']);
  assert.equal(findAll(body, (n) => n.tagName === 'DIALOG').length, 0);
  assert.equal(document.activeElement, opener);
});

test('openBatchRenderDialog keeps mutual cycle checkboxes enabled and toggles the whole group together', async () => {
  const body = setupDialogDom();
  const plan = makePlan({
    order: ['b1', 'b2'],
    boxes: [
      {
        id: 'b1', number: 1, status: 'outdated', reason: 'Length changed',
        following_id: 'b2', incompatible_rebuild: true,
        incompatible_reason: 'Overlap changed', required_continuations: ['b2'],
      },
      {
        id: 'b2', number: 2, status: 'outdated', reason: 'Old res',
        upstream_prerequisites: [{id: 'b1', number: 1, reason: 'Resolution changed'}],
      },
    ],
  });

  const promise = openBatchRenderDialog({plan, mount: body});
  const dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  let checkboxes = findAll(dialog, (n) => n.tagName === 'INPUT' && n.attributes.get('type') === 'checkbox');
  assert.equal(checkboxes.length, 2);
  assert.equal(checkboxes[0].disabled, false, 'mutual cycle checkbox 1 must stay enabled');
  assert.equal(checkboxes[1].disabled, false, 'mutual cycle checkbox 2 must stay enabled');
  assert.match(dialog.textContent, /Linked with Clip 2/);
  assert.match(dialog.textContent, /Linked with Clip 1/);

  // Unchecking Clip 1 removes BOTH Clip 1 and Clip 2.
  checkboxes[0].checked = false;
  checkboxes[0].fire('change');
  checkboxes = findAll(dialog, (n) => n.tagName === 'INPUT' && n.attributes.get('type') === 'checkbox');
  assert.equal(checkboxes[0].checked, false);
  assert.equal(checkboxes[1].checked, false);
  assert.equal(buttonNamed(dialog, 'Re-render 0 in order').disabled, true);

  // Re-checking Clip 1 adds its mutual partner Clip 2 back cleanly.
  checkboxes[0].checked = true;
  checkboxes[0].fire('change');
  checkboxes = findAll(dialog, (n) => n.tagName === 'INPUT' && n.attributes.get('type') === 'checkbox');
  assert.equal(checkboxes[0].checked, true);
  assert.equal(checkboxes[1].checked, true);
  assert.equal(checkboxes[0].disabled, false);
  assert.equal(checkboxes[1].disabled, false);
  assert.equal(buttonNamed(dialog, 'Re-render 2 in order').disabled, false);

  buttonNamed(dialog, 'Cancel').click();
  assert.deepEqual(await promise, {action: 'cancel'});
});

test('openBatchRenderDialog handles Select none, Skip outdated states, and dismiss paths', async () => {
  const body = setupDialogDom();
  const opener = document.createElement('button');
  body.append(opener);

  // 1) unrendered === 0: Skip outdated hidden; Select none disables primary button.
  const rerenderPlan = makePlan({
    order: ['b1', 'b2'],
    boxes: [
      {id: 'b1', number: 1, status: 'outdated', reason: 'Prompt changed', following_id: 'b2'},
      {
        id: 'b2', number: 2, status: 'outdated', reason: 'Old res',
        upstream_prerequisites: [{id: 'b1', number: 1, reason: 'Resolution changed'}],
      },
    ],
  });
  const p1 = openBatchRenderDialog({plan: rerenderPlan, mount: body, opener});
  let dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  assert.throws(() => buttonNamed(dialog, 'Skip outdated (0)'));
  assert.match(dialog.textContent, /Required by Clip 2/);
  let cbs = findAll(dialog, (n) => n.tagName === 'INPUT' && n.attributes.get('type') === 'checkbox');
  assert.equal(cbs[0].disabled, true);
  assert.equal(cbs[1].disabled, false);

  buttonNamed(dialog, 'Select none').click();
  cbs = findAll(dialog, (n) => n.tagName === 'INPUT' && n.attributes.get('type') === 'checkbox');
  assert.equal(cbs.every((cb) => !cb.checked && !cb.disabled), true);
  assert.equal(buttonNamed(dialog, 'Re-render 0 in order').disabled, true);

  let escStopped = false;
  dialog.dispatchEvent({
    type: 'keydown',
    key: 'Escape',
    bubbles: true,
    preventDefault() {},
    stopPropagation() { escStopped = true; },
  });
  assert.equal(escStopped, true);
  assert.deepEqual(await p1, {action: 'cancel'});
  assert.equal(document.activeElement, opener);

  // 2) Blocked Skip outdated disabled with explanatory title; backdrop click cancels.
  const blockedPlan = makePlan({
    order: ['b1', 'b2'],
    boxes: [
      {id: 'b1', number: 1, status: 'outdated', reason: 'Resolution changed', following_id: 'b2'},
      {
        id: 'b2', number: 2, status: 'pending',
        upstream_prerequisites: [{id: 'b1', number: 1, reason: 'Resolution changed'}],
      },
    ],
  });
  const p2 = openBatchRenderDialog({plan: blockedPlan, mount: body, opener});
  dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  const skipBlocked = buttonNamed(dialog, 'Skip outdated (1)');
  assert.equal(skipBlocked.disabled, true);
  assert.match(skipBlocked.title, /Clip 2 requires Clip 1/);
  dialog.dispatchEvent({type: 'click', target: dialog, bubbles: true, preventDefault() {}, stopPropagation() {}});
  assert.deepEqual(await p2, {action: 'cancel'});
  assert.equal(findAll(body, (n) => n.tagName === 'DIALOG').length, 0);

  // 3) Unblocked Skip outdated resolves {action: 'skip_outdated'}.
  const unblockedPlan = makePlan({
    order: ['b1', 'b2'],
    boxes: [
      {id: 'b1', number: 1, status: 'outdated', reason: 'Prompt changed'},
      {id: 'b2', number: 2, status: 'pending'},
    ],
  });
  const p3 = openBatchRenderDialog({plan: unblockedPlan, mount: body, opener});
  dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  const skipOk = buttonNamed(dialog, 'Skip outdated (1)');
  assert.equal(skipOk.disabled, false);
  skipOk.click();
  assert.deepEqual(await p3, {action: 'skip_outdated'});
  assert.equal(findAll(body, (n) => n.tagName === 'DIALOG').length, 0);
});

test('openBatchRenderDialog collapses render order preview past 12 steps with +N more toggle', async () => {
  const body = setupDialogDom();
  const boxes = Array.from({length: 14}, (_, i) => ({
    id: `b${i + 1}`,
    number: i + 1,
    status: i === 0 ? 'outdated' : 'pending',
    reason: i === 0 ? 'Prompt changed' : '',
  }));
  const plan = makePlan({order: boxes.map((b) => b.id), boxes});
  const p = openBatchRenderDialog({plan, mount: body});
  const dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  const moreBtn = buttonNamed(dialog, '+2 more');
  assert.match(moreBtn.title, /Clip 14/);
  moreBtn.click();
  assert.match(dialog.textContent, /Clip 14 \(new\)/);
  buttonNamed(dialog, 'Cancel').click();
  await p;
});
