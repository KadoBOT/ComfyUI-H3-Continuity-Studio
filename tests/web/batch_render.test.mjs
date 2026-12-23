import assert from 'node:assert/strict';
import test from 'node:test';
import {installDom, findAll, buttonNamed} from './fake_dom.mjs';
import * as editorMod from '../../web/h3c_timeline_editor.mjs';
import {TimelineFace} from '../../web/h3c_timeline_face.mjs';
const {buildRunRequest, TimelineEditor} = editorMod;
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
  proto.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', {get: () => ({valid: true})});
  proto.querySelectorAll ??= () => [];
  proto.querySelector ??= () => null;
  proto.setCustomValidity ??= () => {};
  proto.pause ??= () => {};
  proto.load ??= () => {};
  proto.play ??= () => Promise.resolve();
  proto.closest ??= function closest(selector) {
    const classes = String(selector || '')
      .split(',')
      .map((part) => part.trim())
      .filter((part) => part.startsWith('.'))
      .map((part) => part.slice(1));
    if (classes.length) {
      let cur = this;
      while (cur) {
        if (classes.some((name) => cur.classList?.contains?.(name))) return cur;
        cur = cur.parentNode;
      }
    }
    return null;
  };
  return body;
}

function makeEditor(doc, hostOverrides = {}) {
  const calls = {queue: [], queueSteps: [], preflight: 0, refresh: 0, undo: 0, writes: 0};
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(value) { this.text = value; calls.writes += 1; },
    context: () => 22,
    connected: () => ({images: [], audios: []}),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    changed() {},
    hasVideo: () => true,
    feeding: () => false,
    undoStep: () => { calls.undo += 1; },
    refresh: async () => { calls.refresh += 1; },
    queue: async (...args) => { calls.queue.push(args); },
    queueSteps: async (steps) => { calls.queueSteps.push(steps); },
    ...hostOverrides,
  };
  const editor = new TimelineEditor(host);
  return {editor, host, calls};
}

const flushMicrotasks = () => new Promise((resolve) => setTimeout(resolve, 0));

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

test('resolveBatchSteps and openBatchRenderDialog lock externally required cycle until outer clip is unchecked', async () => {
  const body = setupDialogDom();
  const plan = makePlan({
    order: ['A', 'B', 'C'],
    boxes: [
      {
        id: 'A', number: 1, status: 'outdated', reason: 'Resolution changed',
        following_id: 'B', incompatible_rebuild: true,
        incompatible_reason: 'Overlap changed', required_continuations: ['B'],
      },
      {
        id: 'B', number: 2, status: 'outdated', reason: 'Resolution changed',
        upstream_prerequisites: [{id: 'A', number: 1, reason: 'Resolution changed'}],
      },
      {
        id: 'C', number: 3, status: 'outdated', reason: 'Visual memory source resolution changed',
        upstream_prerequisites: [{id: 'A', number: 1, reason: 'Visual memory source resolution changed'}],
      },
    ],
  });

  const allThree = resolveBatchSteps(plan, new Set(['box:A', 'box:B', 'box:C']));
  assert.deepEqual(allThree.locked_required.A.mutual_group, []);
  assert.equal(allThree.locked_required.A.caused_by_id, 'C');
  assert.deepEqual(allThree.locked_required.B.mutual_group, []);
  assert.equal(allThree.locked_required.B.caused_by_id, 'C');
  assert.equal(allThree.locked_required.C, undefined);

  const promise = openBatchRenderDialog({plan, mount: body});
  const dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  let checkboxes = findAll(dialog, (n) => n.tagName === 'INPUT' && n.attributes.get('type') === 'checkbox');
  assert.equal(checkboxes.length, 3);
  assert.equal(checkboxes[0].disabled, true);
  assert.equal(checkboxes[1].disabled, true);
  assert.equal(checkboxes[2].disabled, false);
  assert.match(dialog.textContent, /Required by Clip 3/);

  // Unchecking C unlocks A and B into a mutual cycle without losing them from selectedKeys.
  checkboxes[2].checked = false;
  checkboxes[2].fire('change');
  checkboxes = findAll(dialog, (n) => n.tagName === 'INPUT' && n.attributes.get('type') === 'checkbox');
  assert.equal(checkboxes[0].checked, true);
  assert.equal(checkboxes[1].checked, true);
  assert.equal(checkboxes[2].checked, false);
  assert.equal(checkboxes[0].disabled, false);
  assert.equal(checkboxes[1].disabled, false);
  assert.match(dialog.textContent, /Linked with Clip 2/);
  assert.match(dialog.textContent, /Linked with Clip 1/);

  // Unchecking A now cleanly unchecks both A and B.
  checkboxes[0].checked = false;
  checkboxes[0].fire('change');
  checkboxes = findAll(dialog, (n) => n.tagName === 'INPUT' && n.attributes.get('type') === 'checkbox');
  assert.equal(checkboxes[0].checked, false);
  assert.equal(checkboxes[1].checked, false);
  assert.equal(checkboxes[2].checked, false);
  assert.equal(buttonNamed(dialog, 'Re-render 0 in order').disabled, true);

  buttonNamed(dialog, 'Cancel').click();
  await promise;
});

test('resolveBatchSteps and openBatchRenderDialog handle soft cycles and keep Skip outdated enabled for soft pending chains', async () => {
  const body = setupDialogDom();

  // 1) outdated A --(soft)--> done D --(hard)--> outdated B --(hard)--> outdated A (unrendered == 0)
  const softCyclePlan = makePlan({
    order: ['A', 'D', 'B'],
    boxes: [
      {
        id: 'A', number: 1, status: 'outdated', reason: 'Resolution changed',
        memory_loop_dependents: [{id: 'D', number: 2, kind: 'memory', reason: 'Uses visual memory from Clip 1'}],
      },
      {
        id: 'D', number: 2, status: 'done',
        upstream_prerequisites: [{id: 'B', number: 3, reason: 'Resolution changed'}],
      },
      {
        id: 'B', number: 3, status: 'outdated', reason: 'Resolution changed',
        upstream_prerequisites: [{id: 'A', number: 1, reason: 'Resolution changed'}],
      },
    ],
  });
  const softCycle = resolveBatchSteps(softCyclePlan, new Set(['box:A', 'box:B']));
  assert.equal(softCycle.locked_required.A.by_unrendered, false);
  assert.deepEqual(softCycle.locked_required.A.mutual_group, ['A', 'B']);
  assert.equal(softCycle.locked_required.B.by_unrendered, false);
  assert.deepEqual(softCycle.locked_required.B.mutual_group, ['A', 'B']);

  const pCycle = openBatchRenderDialog({plan: softCyclePlan, mount: body});
  let dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  let cbs = findAll(dialog, (n) => n.tagName === 'INPUT' && n.attributes.get('type') === 'checkbox');
  assert.equal(cbs[0].disabled, false);
  assert.equal(cbs[1].disabled, false);
  cbs[0].checked = false;
  cbs[0].fire('change');
  cbs = findAll(dialog, (n) => n.tagName === 'INPUT' && n.attributes.get('type') === 'checkbox');
  assert.equal(cbs[0].checked, false);
  assert.equal(cbs[1].checked, false);
  cbs[0].checked = true;
  cbs[0].fire('change');
  cbs = findAll(dialog, (n) => n.tagName === 'INPUT' && n.attributes.get('type') === 'checkbox');
  assert.equal(cbs[0].checked, true);
  assert.equal(cbs[1].checked, true);
  buttonNamed(dialog, 'Cancel').click();
  await pCycle;

  // 2) pending P --(soft)--> done D --(hard)--> outdated A
  const softPendingPlan = makePlan({
    order: ['A', 'D', 'P'],
    boxes: [
      {id: 'A', number: 1, status: 'outdated', reason: 'Resolution changed'},
      {
        id: 'D', number: 2, status: 'done',
        upstream_prerequisites: [{id: 'A', number: 1, reason: 'Resolution changed'}],
      },
      {
        id: 'P', number: 3, status: 'pending',
        memory_loop_dependents: [{id: 'D', number: 2, kind: 'memory', reason: 'Uses visual memory from Clip 3'}],
      },
    ],
  });
  const softPending = resolveBatchSteps(softPendingPlan, new Set(['box:A']));
  assert.equal(softPending.locked_required.A.by_unrendered, true);
  assert.deepEqual(softPending.locked_required.A.mutual_group, []);
  assert.equal(softPending.skip_outdated_blocked.blocked, false);

  const pPending = openBatchRenderDialog({plan: softPendingPlan, mount: body});
  dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  cbs = findAll(dialog, (n) => n.tagName === 'INPUT' && n.attributes.get('type') === 'checkbox');
  assert.equal(cbs[0].disabled, true);
  const skipBtn = buttonNamed(dialog, 'Skip outdated (1)');
  assert.equal(skipBtn.disabled, false);
  buttonNamed(dialog, 'Cancel').click();
  await pPending;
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

test('test_render_head_and_face_states_across_all_four_combinations', () => {
  setupDialogDom();
  const doc = {
    version: 1,
    boxes: [
      {id: 'b1', frames: 39, prompt: 'One', layers: [{id: 'l1', prompt: 'Alt'}]},
      {id: 'b2', frames: 39, prompt: 'Two'},
      {id: 'b3', frames: 39, prompt: 'Three'},
      {id: 'imp', frames: 39, prompt: '', imported: true},
      {id: 'pin', frames: 39, prompt: 'Pinned', source_take: '2026-01-01T00-00-00'},
      {id: 'frz', frames: 39, prompt: 'Frozen', freeze: {source_take: '2026-01-01T00-00-00', frame: 0}},
    ],
  };
  const {editor} = makeEditor(doc);
  const face = new TimelineFace({editor, open() {}, renderNext() {}, renderAll() {}});
  const syncFace = () => face.update({
    summary: editor.summaryEl.textContent,
    progress: '',
    allLabel: editor.renderButton.textContent,
    canRender: !editor.renderButton.disabled,
    canRenderNext: !editor.renderNextButton.disabled,
    canRenderAll: !editor.renderButton.disabled,
  });

  // 1) (remaining=0, outdated=0) — imported/pinned/frozen outdated clips are excluded.
  editor.setStatus({
    ok: true,
    message: '3/3 done',
    boxes: [
      {id: 'b1', status: 'done', videos: [{id: 'l1', status: 'done'}]},
      {id: 'b2', status: 'done'},
      {id: 'b3', status: 'done'},
      {id: 'imp', status: 'outdated'},
      {id: 'pin', status: 'outdated'},
      {id: 'frz', status: 'outdated'},
    ],
  });
  syncFace();
  assert.equal(editor.outdatedCount(), 0);
  assert.equal(editor.remaining(), 0);
  assert.equal(editor.renderButton.textContent, 'All rendered');
  assert.equal(editor.renderButton.disabled, true);
  assert.equal(editor.renderNextButton.disabled, true);
  assert.equal(face.allButton.disabled, true);
  assert.equal(face.nextButton.disabled, true);

  // 2) (remaining=3, outdated=0) — b1/b2/b3 pending with imported/pinned/frozen outdated clips excluded.
  const doc3 = {
    version: 1,
    boxes: [
      {id: 'b1', frames: 39, prompt: 'One'},
      {id: 'b2', frames: 39, prompt: 'Two'},
      {id: 'b3', frames: 39, prompt: 'Three'},
      {id: 'imp', frames: 39, prompt: '', imported: true},
      {id: 'pin', frames: 39, prompt: 'Pinned', source_take: '2026-01-01T00-00-00'},
      {id: 'frz', frames: 39, prompt: 'Frozen', freeze: {source_take: '2026-01-01T00-00-00', frame: 0}},
    ],
  };
  const {editor: ed3} = makeEditor(doc3);
  const face3 = new TimelineFace({editor: ed3, open() {}, renderNext() {}, renderAll() {}});
  const sync3 = () => face3.update({
    summary: ed3.summaryEl.textContent,
    progress: '',
    allLabel: ed3.renderButton.textContent,
    canRender: !ed3.renderButton.disabled,
    canRenderNext: !ed3.renderNextButton.disabled,
    canRenderAll: !ed3.renderButton.disabled,
  });
  ed3.setStatus({
    ok: true,
    message: '0/3 done',
    boxes: [
      {id: 'b1', status: 'pending'},
      {id: 'b2', status: 'pending'},
      {id: 'b3', status: 'pending'},
      {id: 'imp', status: 'outdated'},
      {id: 'pin', status: 'outdated'},
      {id: 'frz', status: 'outdated'},
    ],
  });
  sync3();
  assert.equal(ed3.remaining(), 3);
  assert.equal(ed3.outdatedCount(), 0);
  assert.equal(ed3.renderButton.textContent, 'Render 3 remaining');
  assert.equal(ed3.renderButton.disabled, false);
  assert.equal(ed3.renderNextButton.disabled, false);
  assert.equal(face3.allButton.disabled, false);
  assert.equal(face3.nextButton.disabled, false);

  // 3) (remaining=3, outdated=2) — 3 pending boxes + 1 outdated box + 1 outdated video layer (excluding imp/pin/frz).
  const docMixed = {
    version: 1,
    boxes: [
      {id: 'b1', frames: 39, prompt: 'One', layers: [{id: 'l1', prompt: 'Alt'}]},
      {id: 'b2', frames: 39, prompt: 'Two'},
      {id: 'b3', frames: 39, prompt: 'Three'},
      {id: 'b4', frames: 39, prompt: 'Four'},
      {id: 'imp', frames: 39, prompt: '', imported: true},
      {id: 'pin', frames: 39, prompt: 'Pinned', source_take: '2026-01-01T00-00-00'},
      {id: 'frz', frames: 39, prompt: 'Frozen', freeze: {source_take: '2026-01-01T00-00-00', frame: 0}},
    ],
  };
  const {editor: edMix} = makeEditor(docMixed);
  const faceMix = new TimelineFace({editor: edMix, open() {}, renderNext() {}, renderAll() {}});
  edMix.setStatus({
    ok: true,
    message: '1/4 done',
    boxes: [
      {id: 'b1', status: 'outdated', videos: [{id: 'l1', status: 'outdated'}]},
      {id: 'b2', status: 'pending'},
      {id: 'b3', status: 'pending'},
      {id: 'b4', status: 'pending'},
      {id: 'imp', status: 'outdated'},
      {id: 'pin', status: 'outdated'},
      {id: 'frz', status: 'outdated'},
    ],
  });
  faceMix.update({
    summary: edMix.summaryEl.textContent,
    progress: '',
    allLabel: edMix.renderButton.textContent,
    canRender: !edMix.renderButton.disabled,
    canRenderNext: !edMix.renderNextButton.disabled,
    canRenderAll: !edMix.renderButton.disabled,
  });
  assert.equal(edMix.remaining(), 3);
  assert.equal(edMix.outdatedCount(), 2);
  assert.equal(edMix.renderButton.textContent, 'Render 3 remaining (+2 outdated)');
  assert.equal(edMix.renderButton.disabled, false);
  assert.equal(edMix.renderNextButton.disabled, false);
  assert.equal(faceMix.allButton.disabled, false);
  assert.equal(faceMix.nextButton.disabled, false);

  // 4) (remaining=0, outdated=2) — renderButton/face.allButton enabled, renderNextButton/face.nextButton disabled.
  editor.setStatus({
    ok: true,
    message: '3/3 done',
    boxes: [
      {id: 'b1', status: 'outdated', videos: [{id: 'l1', status: 'outdated'}]},
      {id: 'b2', status: 'done'},
      {id: 'b3', status: 'done'},
      {id: 'imp', status: 'outdated'},
      {id: 'pin', status: 'outdated'},
      {id: 'frz', status: 'outdated'},
    ],
  });
  syncFace();
  assert.equal(editor.remaining(), 0);
  assert.equal(editor.outdatedCount(), 2);
  assert.equal(editor.renderButton.textContent, 'Re-render 2 outdated');
  assert.equal(editor.renderButton.disabled, false);
  assert.equal(editor.renderNextButton.disabled, true);
  assert.equal(face.allButton.disabled, false);
  assert.equal(face.nextButton.disabled, true);

  // Backward compatibility: omitting canRenderNext/canRenderAll falls back to canRender.
  face.update({summary: 's', progress: '', allLabel: 'All', canRender: true});
  assert.equal(face.allButton.disabled, false);
  assert.equal(face.nextButton.disabled, false);
  face.update({summary: 's', progress: '', allLabel: 'All', canRender: false});
  assert.equal(face.allButton.disabled, true);
  assert.equal(face.nextButton.disabled, true);
});

test('test_editor_queue_fast_path_when_no_outdated', async () => {
  setupDialogDom();
  const doc = {
    version: 1,
    boxes: [
      {id: 'b1', frames: 39, prompt: 'One', seed: 10},
      {id: 'b2', frames: 39, prompt: 'Two', seed: 20},
    ],
  };
  const {editor, calls} = makeEditor(doc, {
    batchPreflight: async () => {
      calls.preflight += 1;
      throw new Error('batchPreflight must not be called when outdated === 0');
    },
  });
  editor.setStatus({
    ok: true,
    message: '0/2 done',
    boxes: [
      {id: 'b1', status: 'pending'},
      {id: 'b2', status: 'pending'},
    ],
  });

  await editor.queue();
  assert.equal(calls.preflight, 0);
  assert.equal(calls.queue.length, 1);
  assert.equal(calls.queue[0][0], 2);
  assert.equal(calls.queueSteps.length, 0);
});

test('test_editor_queue_managed_submits_directly', async () => {
  const body = setupDialogDom();
  const doc = {
    version: 1,
    boxes: [
      {id: 'b1', frames: 39, prompt: 'One', seed: 10},
      {id: 'b2', frames: 39, prompt: 'Two', seed: 20},
    ],
  };
  const {editor, calls} = makeEditor(doc, {
    isManaged: () => true,
    batchPreflight: async () => {
      calls.preflight += 1;
      throw new Error('batchPreflight must not be called in managed mode');
    },
  });
  editor.setStatus({
    ok: true,
    message: '2/2 done',
    boxes: [
      {id: 'b1', status: 'outdated'},
      {id: 'b2', status: 'outdated'},
    ],
  });

  await editor.queue();
  assert.equal(calls.preflight, 0);
  assert.equal(findAll(body, (n) => n.tagName === 'DIALOG').length, 0);
  assert.equal(calls.queue.length, 1);
  assert.equal(calls.queue[0][0], 2);
  assert.equal(calls.queueSteps.length, 0);
});

test('test_editor_queue_dialog_paths_and_snapshot_guard', async () => {
  const body = setupDialogDom();
  const doc = {
    version: 1,
    boxes: [
      {id: 'b1', frames: 39, prompt: 'One', seed: 10},
      {id: 'b2', frames: 39, prompt: 'Two', seed: 20},
      {id: 'b3', frames: 39, prompt: 'Three', seed: 30},
    ],
  };
  const plan = makePlan({
    order: ['b1', 'b2', 'b3'],
    boxes: [
      {id: 'b1', number: 1, status: 'outdated', reason: 'Prompt changed', following_id: 'b2'},
      {id: 'b2', number: 2, status: 'done'},
      {id: 'b3', number: 3, status: 'pending'},
    ],
  });
  let snapshotValid = true;
  const {editor, calls} = makeEditor(doc, {
    batchPreflight: async () => {
      calls.preflight += 1;
      return {plan, snapshot: 'snap-1', isUnchanged: () => snapshotValid};
    },
  });
  editor.setStatus({
    ok: true,
    message: '2/3 done',
    boxes: [
      {id: 'b1', status: 'outdated'},
      {id: 'b2', status: 'done'},
      {id: 'b3', status: 'pending'},
    ],
  });

  // 1) 'cancel' -> queues nothing; buttons disabled while dialog is open and restored after.
  let p = editor.queue();
  await flushMicrotasks();
  assert.equal(editor.renderButton.disabled, true);
  assert.equal(editor.renderNextButton.disabled, true);
  let dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  assert.ok(dialog);
  buttonNamed(dialog, 'Cancel').click();
  await p;
  assert.equal(editor.renderButton.disabled, false);
  assert.equal(editor.renderNextButton.disabled, false);
  assert.equal(calls.queue.length, 0);
  assert.equal(calls.queueSteps.length, 0);

  // 2) 'skip_outdated' -> calls host.queue(remaining).
  p = editor.queue();
  await flushMicrotasks();
  dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  buttonNamed(dialog, 'Skip outdated (1)').click();
  await p;
  assert.equal(calls.queue.length, 1);
  assert.equal(calls.queue[0][0], 1);
  assert.equal(calls.queueSteps.length, 0);

  // 3) 'render' with all outdated unchecked (unrendered > 0) -> falls back to host.queue(remaining).
  p = editor.queue();
  await flushMicrotasks();
  dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  const cb = findAll(dialog, (n) => n.tagName === 'INPUT' && n.attributes.get('type') === 'checkbox')[0];
  cb.checked = false;
  cb.fire('change');
  buttonNamed(dialog, 'Render 1 in order').click();
  await p;
  assert.equal(calls.queue.length, 2);
  assert.equal(calls.queue[1][0], 1);
  assert.equal(calls.queueSteps.length, 0);

  // 4) 'render' with mixed steps -> calls host.queueSteps(steps) in exact order.
  p = editor.queue();
  await flushMicrotasks();
  dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  buttonNamed(dialog, 'Render 2 in order').click();
  await p;
  assert.equal(calls.queueSteps.length, 1);
  assert.deepEqual(calls.queueSteps[0].map((s) => [s.kind, s.id, s.role, s.defer_full_video]), [
    ['box', 'b1', 'outdated', true],
    ['box', 'b3', 'unrendered', false],
  ]);

  // 5) Snapshot mismatch while dialog is open -> reports error in status and queues nothing.
  p = editor.queue();
  await flushMicrotasks();
  dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  snapshotValid = false;
  buttonNamed(dialog, 'Render 2 in order').click();
  await p;
  assert.equal(calls.queueSteps.length, 1);
  assert.equal(calls.queue.length, 2);
  assert.match(editor.status?.unavailable ?? editor.status?.error ?? '', /Timeline changed while reviewing the batch/);
});

test('test_lazy_per_step_preparation_and_rollback', () => {
  const {prepareBatchStep} = editorMod;
  assert.equal(typeof prepareBatchStep, 'function');

  const state = {
    version: 1,
    boxes: [
      {id: 'b1', frames: 56, trim_out: 39, cut: true, seed: 111, seed_mode: 'randomize', prompt: 'One', layers: [{id: 'l1', seed: 333, seed_mode: 'randomize', prompt: 'Alt'}]},
      {id: 'b2', frames: 56, trim_out: 39, cut: true, seed: 222, seed_mode: 'randomize', prompt: 'Two'},
    ],
    bridges: [{before: 'b2', mode: 'insert', frames: 12}],
  };
  const seeds = [9001, 9002, 9003, 9004];
  let seedCursor = 0;
  let commits = 0;
  let undos = 0;
  const nextSeed = () => seeds[seedCursor++];
  const step0 = {kind: 'box', id: 'b1', number: 1, role: 'outdated', unfreeze_ending: false};
  const step1 = {kind: 'box', id: 'b2', number: 2, role: 'outdated', unfreeze_ending: false};

  // Before Step 0 posts: ONLY b1 has commitClipEditsForRender and seed roll applied; b2 retains trim_out and original seed.
  const prep0 = prepareBatchStep({
    state,
    step: step0,
    context: 22,
    undoStep: () => { undos += 1; },
    commit: () => { commits += 1; },
    nextSeed,
  });
  assert.equal(prep0.boxNum, 1);
  assert.equal(prep0.changed, true);
  assert.equal(undos, 1);
  assert.equal(commits, 1);
  assert.equal(state.boxes[0].trim_out, undefined);
  assert.equal(state.boxes[0].frames, 39);
  assert.equal(state.boxes[0].seed, 9001);
  assert.equal(state.boxes[1].trim_out, 39);
  assert.equal(state.boxes[1].frames, 56);
  assert.equal(state.boxes[1].seed, 222);

  // If Step 0 fails before /prompt accepts it, b1's editBackup is restored and b2 is untouched.
  prep0.restore();
  assert.equal(state.boxes[0].trim_out, 39);
  assert.equal(state.boxes[0].frames, 56);
  assert.equal(state.boxes[0].seed, 111);
  assert.equal(state.boxes[1].trim_out, 39);
  assert.equal(state.boxes[1].seed, 222);
  assert.equal(commits, 2);

  // Layer step rolls randomized seed on that layer only and restores on failure.
  const layerPrep = prepareBatchStep({
    state,
    step: {kind: 'layer', id: 'l1', box_id: 'b1', box_number: 1, label: '1.2', role: 'outdated'},
    context: 22,
    commit: () => { commits += 1; },
    nextSeed,
  });
  assert.equal(layerPrep.layerId, 'l1');
  assert.equal(layerPrep.boxNum, null);
  assert.equal(layerPrep.displayBox, 1);
  assert.equal(state.boxes[0].layers[0].seed, 9002);
  layerPrep.restore();
  assert.equal(state.boxes[0].layers[0].seed, 333);

  // Bridge step resolves active kept bridge and throws clearly if missing/bypassed.
  const bridgePrep = prepareBatchStep({
    state,
    step: {kind: 'bridge', id: 'b2', number: 2, mode: 'insert', role: 'affected'},
    context: 22,
  });
  assert.equal(bridgePrep.bridgeId, 'b2');
  state.bridges[0].bypass = true;
  assert.throws(
    () => prepareBatchStep({state, step: {kind: 'bridge', id: 'b2', number: 2, mode: 'insert', role: 'affected'}, context: 22}),
    (err) => err.status === 400 && /b2/.test(err.message),
  );

  // Step 0 succeeds, then b2 is deleted before Step 1 posts -> throws clear error naming missing clip instead of wrong index.
  prepareBatchStep({state, step: step0, context: 22, nextSeed});
  state.boxes = state.boxes.filter((b) => b.id !== 'b2');
  assert.throws(
    () => prepareBatchStep({state, step: step1, context: 22, nextSeed}),
    (err) => err.status === 400 && /Clip 2/.test(err.message) && /b2/.test(err.message),
  );
});

test('test_editor_queue_concurrent_stale_calls_run_single_preflight_and_dialog', async () => {
  const body = setupDialogDom();
  const doc = {
    version: 1,
    boxes: [
      {id: 'b1', frames: 39, prompt: 'One', seed: 10},
      {id: 'b2', frames: 39, prompt: 'Two', seed: 20},
    ],
  };
  const plan = makePlan({
    order: ['b1', 'b2'],
    boxes: [
      {id: 'b1', number: 1, status: 'outdated', reason: 'Prompt changed', following_id: 'b2'},
      {id: 'b2', number: 2, status: 'done'},
    ],
  });
  let resolveRefresh;
  const refreshPromise = new Promise((resolve) => { resolveRefresh = resolve; });
  const {editor, calls} = makeEditor(doc, {
    refresh: async () => {
      calls.refresh += 1;
      await refreshPromise;
      editor.setStatus({
        ok: true,
        message: '2/2 done',
        boxes: [
          {id: 'b1', status: 'outdated'},
          {id: 'b2', status: 'done'},
        ],
      });
    },
    batchPreflight: async () => {
      calls.preflight += 1;
      return {plan, snapshot: 'snap-1', isUnchanged: () => true};
    },
  });
  assert.equal(editor.stale, true);

  const p1 = editor.queue();
  const p2 = editor.queue();
  resolveRefresh();
  await flushMicrotasks();

  const dialogs = findAll(body, (n) => n.tagName === 'DIALOG');
  assert.equal(calls.preflight, 1, 'concurrent stale queue() calls must trigger only one batchPreflight()');
  assert.equal(dialogs.length, 1, 'concurrent stale queue() calls must open only one dialog');

  buttonNamed(dialogs[0], 'Cancel').click();
  await Promise.all([p1, p2]);
  assert.equal(editor.batchBusy, false);
  assert.equal(calls.queue.length, 0);
  assert.equal(calls.queueSteps.length, 0);
});

test('test_prepare_batch_step_rejects_mid_batch_ineligible_box_and_layer_without_mutation', () => {
  const {prepareBatchStep} = editorMod;
  const cases = [
    {label: 'source_take', extra: {source_take: '2026-01-01T00-00-00'}},
    {label: 'freeze', extra: {freeze: {source_take: '2026-01-01T00-00-00', frame: 0}}},
    {label: 'imported', extra: {imported: true}},
  ];

  for (const {label, extra} of cases) {
    const state = {
      version: 1,
      boxes: [
        {
          id: 'b2',
          frames: 56,
          trim_out: 39,
          cut: true,
          seed: 222,
          seed_mode: 'randomize',
          prompt: 'Pinned',
          layers: [{id: 'l1', seed: 333, seed_mode: 'randomize', prompt: 'Alt'}],
          ...extra,
        },
      ],
    };
    const before = structuredClone(state);
    let commits = 0;
    let undos = 0;

    assert.throws(
      () => prepareBatchStep({
        state,
        step: {kind: 'box', id: 'b2', number: 2, role: 'outdated', unfreeze_ending: false},
        context: 22,
        undoStep: () => { undos += 1; },
        commit: () => { commits += 1; },
        nextSeed: () => 9999,
      }),
      (err) => err.status === 400 && /b2/.test(err.message) && /eligible/i.test(err.message),
      `box step must reject ${label} with status 400`,
    );
    assert.deepEqual(state, before, `box step must leave ${label} clip unmodified`);
    assert.equal(commits, 0);
    assert.equal(undos, 0);

    assert.throws(
      () => prepareBatchStep({
        state,
        step: {kind: 'layer', id: 'l1', box_id: 'b2', box_number: 2, label: '2.2', role: 'outdated'},
        context: 22,
        undoStep: () => { undos += 1; },
        commit: () => { commits += 1; },
        nextSeed: () => 9999,
      }),
      (err) => err.status === 400 && /b2/.test(err.message) && /eligible/i.test(err.message),
      `layer step must reject ${label} parent with status 400`,
    );
    assert.deepEqual(state, before, `layer step must leave ${label} parent clip unmodified`);
    assert.equal(commits, 0);
    assert.equal(undos, 0);
  }
});
