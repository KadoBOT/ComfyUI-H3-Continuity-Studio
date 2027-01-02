import assert from 'node:assert/strict';
import test from 'node:test';
import {registerHooks} from 'node:module';
import {installDom, findAll, buttonNamed} from './fake_dom.mjs';
import * as editorMod from '../../web/h3c_timeline_editor.mjs';
import {TimelineFace} from '../../web/h3c_timeline_face.mjs';
const {buildRunRequest, prepareBatchStep, TimelineEditor} = editorMod;
import {
  formatBatchDuration,
  itemFrameCount,
  openBatchRenderDialog,
  resolveBatchSteps,
  summarizeBatchWorkload,
} from '../../web/h3c_batch_render.mjs';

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
  proto.matches ??= () => false;
  proto.setCustomValidity ??= () => {};
  proto.pause ??= () => {};
  proto.load ??= () => {};
  proto.play ??= () => Promise.resolve();
  const origCreate = document.createElement.bind(document);
  document.createElement = function (...args) {
    const el = origCreate(...args);
    if (el.style && typeof el.style.removeProperty !== 'function') {
      el.style.removeProperty = (k) => { delete el.style[k]; };
      el.style.setProperty ??= (k, v) => { el.style[k] = v; };
    }
    return el;
  };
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
  let checkboxes = findAll(dialog, (n) => n.tagName === 'INPUT' && n.attributes.get('type') === 'checkbox' && n.dataset?.key);
  assert.equal(checkboxes.length, 3);
  assert.equal(checkboxes[0].disabled, true);
  assert.equal(checkboxes[1].disabled, true);
  assert.equal(checkboxes[2].disabled, false);
  assert.match(dialog.textContent, /Required by Clip 3/);

  // Unchecking C unlocks A and B into a mutual cycle without losing them from selectedKeys.
  checkboxes[2].checked = false;
  checkboxes[2].fire('change');
  checkboxes = findAll(dialog, (n) => n.tagName === 'INPUT' && n.attributes.get('type') === 'checkbox' && n.dataset?.key);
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
  checkboxes = findAll(dialog, (n) => n.tagName === 'INPUT' && n.attributes.get('type') === 'checkbox' && n.dataset?.key);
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

  const checkboxes = findAll(dialog, (n) => n.tagName === 'INPUT' && n.attributes.get('type') === 'checkbox' && n.dataset?.key);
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
  let checkboxes = findAll(dialog, (n) => n.tagName === 'INPUT' && n.attributes.get('type') === 'checkbox' && n.dataset?.key);
  assert.equal(checkboxes.length, 2);
  assert.equal(checkboxes[0].disabled, false, 'mutual cycle checkbox 1 must stay enabled');
  assert.equal(checkboxes[1].disabled, false, 'mutual cycle checkbox 2 must stay enabled');
  assert.match(dialog.textContent, /Linked with Clip 2/);
  assert.match(dialog.textContent, /Linked with Clip 1/);

  // Unchecking Clip 1 removes BOTH Clip 1 and Clip 2.
  checkboxes[0].checked = false;
  checkboxes[0].fire('change');
  checkboxes = findAll(dialog, (n) => n.tagName === 'INPUT' && n.attributes.get('type') === 'checkbox' && n.dataset?.key);
  assert.equal(checkboxes[0].checked, false);
  assert.equal(checkboxes[1].checked, false);
  assert.equal(buttonNamed(dialog, 'Re-render 0 in order').disabled, true);

  // Re-checking Clip 1 adds its mutual partner Clip 2 back cleanly.
  checkboxes[0].checked = true;
  checkboxes[0].fire('change');
  checkboxes = findAll(dialog, (n) => n.tagName === 'INPUT' && n.attributes.get('type') === 'checkbox' && n.dataset?.key);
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

  // 1) (remaining=0, outdated=0) — imported/pinned/frozen outdated clips are excluded;
  // eligible done clips enable "Re-render all" while Render next stays disabled.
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
  assert.equal(editor.rerenderableCount(), 4);
  assert.equal(editor.renderButton.textContent, 'Re-render all');
  assert.equal(editor.renderButton.disabled, false);
  assert.equal(editor.renderNextButton.disabled, true);
  assert.equal(face.allButton.disabled, false);
  assert.equal(face.nextButton.disabled, true);

  // 1b) (remaining=0, outdated=0, rerenderable=0) — only excluded clips (imported/pinned/frozen) or managed mode stays "All rendered" disabled.
  const {editor: edExcl} = makeEditor({
    version: 1,
    boxes: [
      {id: 'imp', frames: 39, prompt: '', imported: true},
      {id: 'pin', frames: 39, prompt: 'Pinned', source_take: '2026-01-01T00-00-00'},
      {id: 'frz', frames: 39, prompt: 'Frozen', freeze: {source_take: '2026-01-01T00-00-00', frame: 0}},
    ],
  });
  edExcl.setStatus({
    ok: true,
    message: '3/3 done',
    boxes: [
      {id: 'imp', status: 'done'},
      {id: 'pin', status: 'done'},
      {id: 'frz', status: 'done'},
    ],
  });
  assert.equal(edExcl.rerenderableCount(), 0);
  assert.equal(edExcl.renderButton.textContent, 'All rendered');
  assert.equal(edExcl.renderButton.disabled, true);

  const {editor: edManagedDone} = makeEditor({
    version: 1,
    boxes: [{id: 'b1', frames: 39, prompt: 'One'}],
  }, {isManaged: () => true});
  edManagedDone.setStatus({ok: true, message: '1/1 done', boxes: [{id: 'b1', status: 'done'}]});
  assert.equal(edManagedDone.renderButton.textContent, 'All rendered');
  assert.equal(edManagedDone.renderButton.disabled, true);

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
    (err) => err.status === 400 && /Bridge before Clip 2/.test(err.message) && !/\bb2\b/.test(err.message),
  );

  // Step 0 succeeds, then b2 is deleted before Step 1 posts -> throws clear error naming missing clip instead of wrong index.
  prepareBatchStep({state, step: step0, context: 22, nextSeed});
  state.boxes = state.boxes.filter((b) => b.id !== 'b2');
  assert.throws(
    () => prepareBatchStep({state, step: step1, context: 22, nextSeed}),
    (err) => err.status === 400 && /Clip 2/.test(err.message) && !/\bb2\b/.test(err.message),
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
      (err) => err.status === 400 && /Clip 2/.test(err.message) && !/\bb2\b/.test(err.message) && /eligible/i.test(err.message),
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
      (err) => err.status === 400 && /Clip 2/.test(err.message) && !/\bb2\b/.test(err.message) && /eligible/i.test(err.message),
      `layer step must reject ${label} parent with status 400`,
    );
    assert.deepEqual(state, before, `layer step must leave ${label} parent clip unmodified`);
    assert.equal(commits, 0);
    assert.equal(undos, 0);
  }
});

test('editor.submit skips upfront trim/seed mutation for multi-step Render all but mutates locally for single-clip runs', async () => {
  setupDialogDom();
  const doc = {
    version: 1,
    boxes: [
      {id: 'b1', frames: 56, trim_out: 39, cut: true, seed: 111, seed_mode: 'randomize', prompt: 'One'},
      {id: 'b2', frames: 56, trim_out: 39, cut: true, seed: 222, seed_mode: 'randomize', prompt: 'Two'},
      {id: 'b3', frames: 56, trim_out: 39, cut: true, seed: 333, seed_mode: 'randomize', prompt: 'Three'},
    ],
  };
  const {editor, calls} = makeEditor(doc);
  editor.setStatus({
    ok: true,
    message: '0/3 done',
    boxes: [
      {id: 'b1', status: 'pending'},
      {id: 'b2', status: 'pending'},
      {id: 'b3', status: 'pending'},
    ],
  });

  // Whole-sequence multi-step Render all -> server prepares each step lazily, browser must NOT mutate trims/seeds upfront.
  await editor.submit(3);
  assert.equal(calls.writes, 0, 'submit(3) must not write upfront trim/seed mutations');
  assert.equal(calls.queue.length, 1);
  assert.equal(calls.queue[0][0], 3);
  for (const [idx, expectedSeed] of [[0, 111], [1, 222], [2, 333]]) {
    assert.equal(editor.state.boxes[idx].frames, 56);
    assert.equal(editor.state.boxes[idx].trim_out, 39);
    assert.equal(editor.state.boxes[idx].seed, expectedSeed);
  }

  // Single-clip submit(1, 1) -> still commits trims and randomizes seed locally before direct /prompt.
  await editor.submit(1, 1);
  assert.ok(calls.writes > 0, 'single-clip submit(1, 1) must persist local trim/seed mutation');
  assert.equal(editor.state.boxes[0].trim_out, undefined);
  assert.equal(editor.state.boxes[0].frames, 39);
  assert.notEqual(editor.state.boxes[0].seed, 111);
  assert.equal(editor.state.boxes[1].trim_out, 39);
  assert.equal(editor.state.boxes[1].seed, 222);
});

test('editor render gating distinguishes paused batch (feeding only) from running batch (batchActive)', async () => {
  setupDialogDom();
  const doc = {
    version: 1,
    boxes: [
      {id: 'b1', frames: 39, prompt: 'One', seed: 10},
      {id: 'b2', frames: 39, cut: true, memory: 'scene', prompt: 'Two', seed: 20},
    ],
    bridges: [{before: 'b2', mode: 'insert', frames: 22, prompt: 'Smooth transition'}],
  };
  let isFeeding = true;
  let isBatchActive = false;
  let batchObj = {id: 'batch-1', state: 'paused'};
  const {editor, calls} = makeEditor(doc, {
    feeding: () => isFeeding,
    batchActive: () => isBatchActive,
    batchState: () => batchObj,
  });
  editor.select(1);
  editor.setStatus({
    ok: true,
    message: '1/2 done',
    boxes: [
      {id: 'b1', status: 'done'},
      {id: 'b2', status: 'pending'},
    ],
    bridges: [{box: 'b2', mode: 'insert', status: 'pending'}],
  });

  // Paused batch: Render / Render next disabled, single-clip Generate / queueBatchTarget / queueBridge enabled.
  assert.equal(editor.renderButton.disabled, true);
  assert.equal(editor.renderNextButton.disabled, true);
  assert.equal(editor.boxRenderButton.disabled, false);
  assert.equal(editor.bridges.renderButton.disabled, false);

  await editor.queueBridge();
  assert.equal(calls.queue.length, 1);
  assert.equal(calls.queue[0][2], 'b2');

  const pausedOutcome = await editor.queueBatchTarget({count: 1, boxIndex: 1});
  assert.equal(pausedOutcome.queued, 1);
  assert.equal(calls.queue.length, 2);

  // Active (running/queued) batch: single-clip Generate / queueBatchTarget / queueBridge are also disabled.
  isBatchActive = true;
  batchObj = {id: 'batch-1', state: 'running'};
  editor.renderHead();
  editor.renderPanelInfo();
  editor.bridges.render();

  assert.equal(editor.renderButton.disabled, true);
  assert.equal(editor.renderNextButton.disabled, true);
  assert.equal(editor.boxRenderButton.disabled, true);
  assert.equal(editor.bridges.renderButton.disabled, true);

  await editor.queueBridge();
  assert.equal(calls.queue.length, 2, 'queueBridge must be blocked while batchActive() is true');
  const activeOutcome = await editor.queueBatchTarget({count: 1, boxIndex: 1});
  assert.equal(activeOutcome.queued, 0, 'queueBatchTarget must be blocked while batchActive() is true');
  assert.equal(calls.queue.length, 2);
});

test('TimelineFace renders Pause / Resume / Stop actions for active and paused batches and hides them when idle', async () => {
  setupDialogDom();
  const doc = {version: 1, boxes: [{id: 'b1', frames: 39, prompt: 'One', seed: 10}]};
  const {editor} = makeEditor(doc);
  let paused = 0;
  const resumeCalls = [];
  const stopCalls = [];
  const face = new TimelineFace({
    editor,
    open() {},
    renderNext() {},
    renderAll() {},
    pauseBatch: () => { paused += 1; },
    resumeBatch: (opts) => { resumeCalls.push(opts ?? null); },
    stopBatch: (opts) => { stopCalls.push(opts); },
  });

  // Idle -> all batch controls hidden, no warn class, generateButton enabled for eligible clip.
  face.update({summary: '1 clip', progress: '', allLabel: 'All rendered', canRender: false, batchState: null});
  assert.equal(face.pauseButton.hidden, true);
  assert.equal(face.resumeButton.hidden, true);
  assert.equal(face.skipStepButton.hidden, true);
  assert.equal(face.cancelBatchButton.hidden, true);
  assert.equal(face.stopButton.hidden, true);
  assert.equal(face.generateButton.disabled, false);
  assert.equal(face.progressEl.classList.contains('h3ct-face-warn'), false);

  // Queued -> generateButton disabled while server batch is queued.
  face.update({
    summary: '1 clip',
    progress: 'Batch queued (0/3)…',
    allLabel: 'Render 3 remaining',
    canRender: false,
    batchState: {id: 'b1', state: 'queued', pause_requested: false},
  });
  assert.equal(face.generateButton.disabled, true);

  // Running -> Pause + Stop shown, Resume + Skip + Cancel batch hidden, generateButton disabled.
  face.update({
    summary: '1 clip',
    progress: 'Batch 1/3 · Clip 1',
    allLabel: 'Render 3 remaining',
    canRender: false,
    batchState: {id: 'b1', state: 'running', pause_requested: false},
  });
  assert.equal(face.generateButton.disabled, true);
  assert.equal(face.pauseButton.hidden, false);
  assert.equal(face.pauseButton.disabled, false);
  assert.equal(face.pauseButton.textContent, 'Pause');
  assert.equal(face.resumeButton.hidden, true);
  assert.equal(face.skipStepButton.hidden, true);
  assert.equal(face.cancelBatchButton.hidden, true);
  assert.equal(face.stopButton.hidden, false);
  face.pauseButton.click();
  await flushMicrotasks();
  face.stopButton.click();
  await flushMicrotasks();
  assert.equal(paused, 1);
  assert.deepEqual(stopCalls.at(-1), {directOnly: false});

  // Pause requested -> Pause button shows Pausing… and is disabled, generateButton stays disabled.
  face.update({
    summary: '1 clip',
    progress: 'Pausing after current clip (1/3)…',
    allLabel: 'Render 3 remaining',
    canRender: false,
    batchState: {id: 'b1', state: 'running', pause_requested: true},
  });
  assert.equal(face.generateButton.disabled, true);
  assert.equal(face.pauseButton.hidden, false);
  assert.equal(face.pauseButton.disabled, true);
  assert.equal(face.pauseButton.textContent, 'Pausing…');

  // Paused (server_restarted, idle watch) -> Resume + Cancel batch shown, Skip hidden, Pause + Stop hidden, warn styling set, generateButton re-enabled.
  face.update({
    summary: '1 clip',
    progress: 'Batch paused after ComfyUI restart (1/3 done). Resume or cancel.',
    allLabel: 'Render 2 remaining',
    canRender: false,
    batchState: {id: 'b1', state: 'paused', pause_reason: 'server_restarted'},
    directRunning: false,
  });
  assert.equal(face.generateButton.disabled, false);
  assert.equal(face.pauseButton.hidden, true);
  assert.equal(face.resumeButton.hidden, false);
  assert.equal(face.resumeButton.textContent, 'Resume');
  assert.equal(face.skipStepButton.hidden, true);
  assert.equal(face.cancelBatchButton.hidden, false);
  assert.equal(face.cancelBatchButton.textContent, 'Cancel batch');
  assert.equal(face.stopButton.hidden, true);
  assert.equal(face.progressEl.classList.contains('h3ct-face-warn'), true);
  face.resumeButton.click();
  await flushMicrotasks();
  assert.deepEqual(resumeCalls.at(-1), null);

  // Paused on step_failed -> Retry, Skip step, and Cancel controls shown and wired.
  face.update({
    summary: '1 clip',
    progress: 'Batch paused after failed step (Clip 2: CUDA OOM) (1/3 done). Retry, skip step, or cancel.',
    allLabel: 'Render 2 remaining',
    canRender: false,
    batchState: {id: 'b1', state: 'paused', pause_reason: 'step_failed', current_label: 'Clip 2', error: {message: 'CUDA OOM'}},
    directRunning: false,
  });
  assert.equal(face.resumeButton.hidden, false);
  assert.equal(face.resumeButton.textContent, 'Retry');
  assert.equal(face.skipStepButton.hidden, false);
  assert.equal(face.skipStepButton.textContent, 'Skip step');
  assert.equal(face.cancelBatchButton.hidden, false);
  assert.equal(face.cancelBatchButton.textContent, 'Cancel');
  assert.equal(face.progressEl.classList.contains('h3ct-face-warn'), true);
  face.resumeButton.click();
  await flushMicrotasks();
  assert.deepEqual(resumeCalls.at(-1), null);
  face.skipStepButton.click();
  await flushMicrotasks();
  assert.deepEqual(resumeCalls.at(-1), {skipFailed: true});
  face.cancelBatchButton.click();
  await flushMicrotasks();
  assert.deepEqual(stopCalls.at(-1), {directOnly: false});

  // Paused on step_interrupted -> Retry, Skip step, and Cancel controls shown.
  face.update({
    summary: '1 clip',
    progress: 'Batch paused after interrupted step (Clip 2: the running prompt was interrupted) (1/3 done). Retry, skip step, or cancel.',
    allLabel: 'Render 2 remaining',
    canRender: false,
    batchState: {id: 'b1', state: 'paused', pause_reason: 'step_interrupted', current_label: 'Clip 2', error: {code: 'interrupted'}},
    directRunning: false,
  });
  assert.equal(face.resumeButton.hidden, false);
  assert.equal(face.resumeButton.textContent, 'Retry');
  assert.equal(face.skipStepButton.hidden, false);
  assert.equal(face.cancelBatchButton.hidden, false);
  assert.equal(face.cancelBatchButton.textContent, 'Cancel');

  // Paused with ineligible clip (boxRenderButton.disabled === true) -> generateButton stays disabled.
  editor.boxRenderButton.disabled = true;
  face.update({
    summary: '1 clip',
    progress: 'Batch paused (1/3 done). Resume or cancel.',
    allLabel: 'Render 2 remaining',
    canRender: false,
    batchState: {id: 'b1', state: 'paused', pause_reason: 'user_paused'},
    directRunning: false,
  });
  assert.equal(face.generateButton.disabled, true);
  editor.boxRenderButton.disabled = false;

  // Paused with an active direct single-clip run -> both Stop (directOnly: true) and Cancel batch (directOnly: false) shown.
  face.update({
    summary: '1 clip',
    progress: 'Rendering box 1 · Batch paused (1/3 done). Resume or cancel.',
    allLabel: 'Render 2 remaining',
    canRender: false,
    batchState: {id: 'b1', state: 'paused', pause_reason: 'user_paused'},
    directRunning: true,
  });
  assert.equal(face.resumeButton.hidden, false);
  assert.equal(face.cancelBatchButton.hidden, false);
  assert.equal(face.stopButton.hidden, false);
  face.stopButton.click();
  await flushMicrotasks();
  assert.deepEqual(stopCalls.at(-1), {directOnly: true});
  face.cancelBatchButton.click();
  await flushMicrotasks();
  assert.deepEqual(stopCalls.at(-1), {directOnly: false});
});

test('TimelineHost wires server batches, h3c-batch-updated, scoped stop, lastEndedPromptId, and blocking newProjectBusy', async () => {
  setupDialogDom();
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  globalThis.window ??= globalThis;
  globalThis.window.addEventListener ??= () => {};
  globalThis.window.removeEventListener ??= () => {};
  globalThis.matchMedia ??= () => ({matches: false, addEventListener() {}, removeEventListener() {}});
  globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
  globalThis.innerWidth ??= 1280;
  globalThis.innerHeight ??= 800;

  const mock = globalThis.__h3cBatchHostMock = {
    extensions: [],
    listeners: new Map(),
    rootGraph: null,
    clearQueueCalls: 0,
    untargetedInterruptCalls: 0,
    fetchCalls: [],
    fetchImpl: null,
    emit(type, detail) {
      for (const fn of this.listeners.get(type) ?? []) fn({detail});
    },
    async graphToPrompt() {
      return {
        workflow: {nodes: [{id: 1, type: 'H3C_Timeline'}]},
        output: {
          '1': {
            class_type: 'H3C_Timeline',
            inputs: {
              name: 'seq-a',
              context_frames: 39,
              timeline: JSON.stringify({
                version: 1,
                boxes: [
                  {id: 'b1', frames: 39, prompt: 'One', seed: 1},
                  {id: 'b2', frames: 39, prompt: 'Two', seed: 2},
                ],
              }),
            },
          },
          '2': {class_type: 'H3C_SaveSegment', inputs: {images: ['1', 0]}},
        },
      };
    },
  };

  registerHooks({
    resolve(specifier, context, nextResolve) {
      if (specifier.endsWith('/scripts/app.js')) return {shortCircuit: true, url: 'h3c-batch-mock://app.js'};
      if (specifier.endsWith('/scripts/api.js')) return {shortCircuit: true, url: 'h3c-batch-mock://api.js'};
      return nextResolve(specifier, context);
    },
    load(url, context, nextLoad) {
      if (url === 'h3c-batch-mock://app.js') {
        return {
          shortCircuit: true,
          format: 'module',
          source: `
            const m = globalThis.__h3cBatchHostMock;
            export const app = {
              get rootGraph() { return m.rootGraph; },
              get graph() { return m.rootGraph; },
              canvas: { pause_rendering: false, setDirty() {} },
              ui: { settings: { getSettingValue() { return false; }, setSettingValue() {} } },
              registerExtension(ext) { m.extensions.push(ext); },
              graphToPrompt: (...args) => m.graphToPrompt(...args),
            };
          `,
        };
      }
      if (url === 'h3c-batch-mock://api.js') {
        return {
          shortCircuit: true,
          format: 'module',
          source: `
            const m = globalThis.__h3cBatchHostMock;
            export const api = {
              clientId: 'batch-test-client',
              apiURL(path) { return path; },
              addEventListener(type, fn) {
                if (!m.listeners.has(type)) m.listeners.set(type, new Set());
                m.listeners.get(type).add(fn);
              },
              removeEventListener(type, fn) { m.listeners.get(type)?.delete(fn); },
              async clearItems(kind) { m.clearQueueCalls += 1; return kind; },
              async interrupt() { m.untargetedInterruptCalls += 1; },
              async fetchApi(url, init = {}) {
                m.fetchCalls.push({url, init});
                if (m.fetchImpl) return m.fetchImpl(url, init);
                return {ok: true, status: 200, json: async () => ({ok: true}), text: async () => '{"ok":true}'};
              },
            };
          `,
        };
      }
      return nextLoad(url, context);
    },
  });

  const {TimelineHost} = await import('../../web/h3c_timeline.js');
  const ext = mock.extensions.find((item) => item.name === 'h3c.timeline');
  assert.ok(ext);
  ext.setup();

  const timelineText = JSON.stringify({
    version: 1,
    boxes: [
      {id: 'b1', frames: 39, prompt: 'One', seed: 1},
      {id: 'b2', frames: 39, prompt: 'Two', seed: 2},
    ],
  });
  const node = {
    id: 1,
    type: 'H3C_Timeline',
    title: 'Timeline',
    inputs: [],
    outputs: [],
    properties: {},
    size: [420, 120],
    widgets: [
      {name: 'name', value: 'seq-a'},
      {name: 'timeline', value: timelineText},
      {name: 'context_frames', value: 39},
    ],
    addWidget(type, name, value, cb, options = {}) { return {type, name, value, callback: cb, options}; },
    addDOMWidget(name, type, element, options = {}) { return {name, type, element, options}; },
    setDirtyCanvas() {},
  };
  mock.rootGraph = {_nodes: [node], links: new Map(), getNodeById: (id) => (id === 1 ? node : null)};
  node.graph = mock.rootGraph;

  const jsonResp = (status, body) => ({
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
    text: async () => JSON.stringify(body),
  });
  mock.fetchImpl = async (url, init = {}) => {
    if (url === '/object_info') {
      return jsonResp(200, {H3C_SaveSegment: {output_node: true}});
    }
    if (url === '/h3c/timeline/batches' && init.method === 'POST') {
      const payload = JSON.parse(init.body);
      return jsonResp(201, {
        ok: true,
        batch: {
          id: 'srv-1',
          sequence: payload.sequence,
          state: 'running',
          mode: payload.mode,
          total_steps: payload.steps.length,
          current_index: 0,
          completed_steps: 0,
          current_prompt_id: 'bp-1',
          current_label: 'Clip 1',
          pause_requested: false,
          pause_reason: '',
          error: null,
        },
      });
    }
    if (url === '/h3c/timeline/batches/srv-1/cancel' && init.method === 'POST') {
      return jsonResp(200, {
        ok: true,
        batch: {id: 'srv-1', sequence: 'seq-a', state: 'cancelled', error: {code: 'cancelled'}},
      });
    }
    if (url.startsWith('/h3c/timeline/batches?')) {
      return jsonResp(200, {ok: true, batches: [], active_batch_id: null, sequence_prompts: []});
    }
    if (url === '/prompt') {
      return jsonResp(200, {prompt_id: 'direct-1'});
    }
    return jsonResp(200, {ok: true});
  };

  const host = new TimelineHost(node);
  try {
    // 1) Multi-step queue(2) submits a server batch.
    const created = await host.queue(2);
    assert.equal(created.id, 'srv-1');
    assert.equal(host.batchState()?.id, 'srv-1');
    assert.equal(host.feeding(), true);
    assert.equal(host.batchActive(), true);

    // 2) Running server batch blocks switching/creating stories with action-specific messages.
    assert.match(host.newProjectBusy() ?? '', /active render.*before creating a project\./i);
    assert.match(host.newProjectBusy('switch') ?? '', /active render.*before switching projects\./i);

    // 3) h3c-batch-updated normalizes batch_id -> id, ignores other sequences, schedules status on step_completed.
    const schedules = [];
    host.schedule = (delay, opts) => { schedules.push({delay, opts}); };
    mock.emit('h3c-batch-updated', {batch_id: 'other-seq-batch', sequence: 'seq-other', state: 'paused'});
    assert.equal(host.batchState()?.id, 'srv-1', 'unrelated sequence event must be ignored');

    mock.emit('h3c-batch-updated', {
      batch_id: 'srv-1',
      sequence: 'seq-a',
      state: 'running',
      current_index: 1,
      completed_steps: 1,
      total_steps: 2,
      current_prompt_id: 'bp-2',
      current_label: 'Clip 2',
      pause_requested: false,
      pause_reason: '',
      step_completed: true,
      error: null,
    });
    assert.equal(host.batchState()?.id, 'srv-1');
    assert.equal(host.batchState()?.completed_steps, 1);
    assert.ok(schedules.some((s) => s.opts?.force === true));

    // 4) Scoped stop on server batch calls /cancel and NEVER calls clearItems or untargeted interrupt.
    await host.stop();
    assert.equal(host.serverBatch, null);
    assert.equal(mock.clearQueueCalls, 0);
    assert.equal(mock.untargetedInterruptCalls, 0);
    assert.ok(mock.fetchCalls.some((c) => c.url === '/h3c/timeline/batches/srv-1/cancel'));

    // 5) Direct run error persists via lastEndedPromptId after RUN_ENDS + trailing executing: null.
    await host.queue(1, 1);
    assert.equal(host.directPromptIds.has('direct-1'), true);
    assert.match(host.newProjectBusy() ?? '', /active render|Story/i);
    mock.emit('execution_start', {prompt_id: 'direct-1'});
    mock.emit('execution_error', {prompt_id: 'direct-1', node_id: '9', node_type: 'Sampler', exception_message: 'Boom'});
    mock.emit('executing', null);
    assert.equal(host.directPromptIds.has('direct-1'), false);
    assert.equal(host.watch().failure?.message, 'Boom');
    assert.match(host.progress(), /Boom/);

    // 6) Scoped stop on direct owned prompt calls /queue {delete} + /interrupt {prompt_id} without global clear/interrupt.
    mock.fetchCalls.length = 0;
    await host.queue(1, 1);
    mock.emit('execution_start', {prompt_id: 'direct-1'});
    await host.stop();
    assert.equal(mock.clearQueueCalls, 0);
    assert.equal(mock.untargetedInterruptCalls, 0);
    assert.ok(mock.fetchCalls.some((c) => c.url === '/queue' && JSON.parse(c.init.body).delete.includes('direct-1')));
    assert.ok(mock.fetchCalls.some((c) => c.url === '/interrupt' && JSON.parse(c.init.body).prompt_id === 'direct-1'));

    // 7) Regression (Finding 1): syncServerBatch() replaces sequencePromptIds (never poisons directPromptIds; only active serverBatch blocks newProjectBusy).
    mock.emit('execution_success', {prompt_id: 'direct-1'});
    const baseFetch = mock.fetchImpl;
    let syncSeqPrompts = ['bp-sync-1', 'stale-99'];
    let syncBatch = {
      id: 'srv-sync',
      sequence: 'seq-a',
      state: 'running',
      mode: 'unrendered',
      total_steps: 2,
      current_index: 0,
      completed_steps: 0,
      current_prompt_id: 'bp-sync-1',
      current_label: 'Clip 1',
      pause_requested: false,
      pause_reason: '',
      error: null,
    };
    mock.fetchImpl = async (url, init = {}) => {
      if (url.startsWith('/h3c/timeline/batches?')) {
        return jsonResp(200, {
          ok: true,
          batches: syncBatch ? [syncBatch] : [],
          active_batch_id: syncBatch?.id ?? null,
          sequence_prompts: syncSeqPrompts,
        });
      }
      if (url === '/h3c/timeline/batches/srv-sync/cancel' && init.method === 'POST') {
        return jsonResp(200, {ok: true, batch: {id: 'srv-sync', sequence: 'seq-a', state: 'cancelled', current_prompt_id: null, error: {code: 'cancelled'}}});
      }
      return baseFetch(url, init);
    };
    await host.syncServerBatch();
    assert.equal(host.directPromptIds.size, 0, 'hydrated sequence_prompts must never enter directPromptIds');
    assert.deepEqual([...host.sequencePromptIds].sort(), ['bp-sync-1', 'stale-99']);
    assert.match(host.newProjectBusy() ?? '', /active render.*before creating a project\./i, 'active server batch must block newProjectBusy()');

    // Subsequent sync replaces stale-99 instead of accumulating forever.
    syncSeqPrompts = ['bp-sync-1'];
    await host.syncServerBatch();
    assert.deepEqual([...host.sequencePromptIds], ['bp-sync-1']);

    // Cancelling the server batch prunes its prompt ID from sequencePromptIds and unblocks newProjectBusy().
    await host.stop();
    assert.equal(host.sequencePromptIds.has('bp-sync-1'), false);
    assert.equal(host.serverBatch, null);
    assert.equal(host.newProjectBusy(), null, 'stopped server batch must unblock newProjectBusy()');

    // 8) Regression (Finding 2): stopping an active direct run while a server batch is paused leaves the paused batch intact.
    host.serverBatch = {
      id: 'srv-paused',
      sequence: 'seq-a',
      state: 'paused',
      mode: 'unrendered',
      total_steps: 4,
      current_index: 1,
      completed_steps: 1,
      current_prompt_id: null,
      pause_requested: false,
      pause_reason: 'user_paused',
      error: null,
    };
    mock.fetchCalls.length = 0;
    await host.queue(1, 1);
    mock.emit('execution_start', {prompt_id: 'direct-1'});
    assert.match(host.progress(), /Rendering clip 1/);
    assert.match(host.progress(), /Batch paused/);
    await host.stop({directOnly: true});
    assert.equal(host.serverBatch?.id, 'srv-paused', 'directOnly stop must keep paused server batch intact');
    assert.equal(host.serverBatch?.state, 'paused');
    assert.equal(mock.fetchCalls.some((c) => c.url.includes('/cancel')), false);
    assert.ok(mock.fetchCalls.some((c) => c.url === '/interrupt' && JSON.parse(c.init.body).prompt_id === 'direct-1'));
    mock.emit('execution_interrupted', {prompt_id: 'direct-1'});

    // 9) Regression (Finding 3): failed /pause, /resume, /cancel, and direct stop surface non-destructive feedMessage without wiping editor.status.boxes.
    const savedBoxes = [{id: 'b1', status: 'done'}, {id: 'b2', status: 'pending'}];
    host.editor.setStatus({ok: true, message: '1/2 done', boxes: savedBoxes});
    mock.fetchImpl = async (url) => {
      if (url.startsWith('/h3c/timeline/batches?')) {
        return jsonResp(200, {ok: true, batches: host.serverBatch ? [host.serverBatch] : [], active_batch_id: host.serverBatch?.id ?? null, sequence_prompts: []});
      }
      if (url.endsWith('/pause')) return jsonResp(500, {ok: false, error: 'pause boom'});
      if (url.endsWith('/resume')) return jsonResp(409, {ok: false, error: 'clip deleted'});
      if (url.endsWith('/cancel')) return jsonResp(500, {ok: false, error: 'cancel boom'});
      if (url === '/queue') return jsonResp(500, {ok: false, error: 'queue boom'});
      return baseFetch(url);
    };
    host.serverBatch = {id: 'srv-err', sequence: 'seq-a', state: 'running', total_steps: 2, current_index: 0, completed_steps: 0};
    await assert.rejects(host.pauseBatch(), /pause boom/);
    assert.match(host.feedNote ?? '', /Could not pause batch: pause boom/);
    assert.match(host.progress(), /pause boom/);
    assert.deepEqual(host.editor.status?.boxes, savedBoxes);

    host.serverBatch = {id: 'srv-err', sequence: 'seq-a', state: 'paused', total_steps: 2, current_index: 0, completed_steps: 0};
    await assert.rejects(host.resumeBatch(), /clip deleted/);
    assert.match(host.feedNote ?? '', /Could not resume batch: clip deleted/);
    assert.match(host.progress(), /clip deleted/);
    assert.deepEqual(host.editor.status?.boxes, savedBoxes);

    await assert.rejects(host.stop(), /cancel boom/);
    assert.match(host.feedNote ?? '', /Could not cancel batch: cancel boom/);
    assert.match(host.progress(), /cancel boom/);
    assert.deepEqual(host.editor.status?.boxes, savedBoxes);

    host.directPromptIds.add('direct-err');
    await assert.rejects(host.stop({directOnly: true}), /queue boom/);
    assert.match(host.feedNote ?? '', /Could not stop render: queue boom/);
    assert.deepEqual(host.editor.status?.boxes, savedBoxes);
    host.directPromptIds.clear();
    host.feedMessage = null;
    mock.fetchImpl = baseFetch;

    // 9b) WebSocket reconnecting/reconnected updates watch connection state and resynchronizes server batch on reconnect.
    mock.fetchCalls.length = 0;
    mock.emit('reconnecting', null);
    assert.equal(host.watch().connection, 'reconnecting');
    mock.emit('reconnected', null);
    await flushMicrotasks();
    assert.equal(host.watch().connection, 'connected');
    assert.ok(
      mock.fetchCalls.some((c) => c.url.startsWith('/h3c/timeline/batches?')),
      'reconnected event must trigger syncServerBatch()',
    );

    // 10) Regression (Final Review): captureBatchGraph() leaves linked context_frames null (no node ID parse, no stale widget fallback) and preserves literal 0.
    const origGraphToPrompt = mock.graphToPrompt;
    const ctxWidget = node.widgets.find((w) => w.name === 'context_frames');
    ctxWidget.value = 22;
    mock.graphToPrompt = async () => ({
      workflow: {nodes: [{id: 1, type: 'H3C_Timeline'}, {id: 10, type: 'PrimitiveInt'}]},
      output: {
        '1': {
          class_type: 'H3C_Timeline',
          inputs: {name: 'seq-a', context_frames: ['10', 0], timeline: timelineText},
        },
        '10': {class_type: 'PrimitiveInt', inputs: {value: 24}},
        '2': {class_type: 'H3C_SaveSegment', inputs: {images: ['1', 0]}},
      },
    });
    const linkedGraph = await host.captureBatchGraph();
    assert.equal(linkedGraph.context_frames, null, 'linked context_frames must be null, never node ID 10 or stale widget 22');

    mock.graphToPrompt = async () => ({
      workflow: {nodes: [{id: 1, type: 'H3C_Timeline'}]},
      output: {
        '1': {
          class_type: 'H3C_Timeline',
          inputs: {name: 'seq-a', context_frames: 0, timeline: timelineText},
        },
        '2': {class_type: 'H3C_SaveSegment', inputs: {images: ['1', 0]}},
      },
    });
    const zeroGraph = await host.captureBatchGraph();
    assert.equal(zeroGraph.context_frames, 0, 'literal context_frames 0 must be preserved, not coerced to 39');
    mock.graphToPrompt = origGraphToPrompt;
    ctxWidget.value = 39;

    // 11) Regression (Final Review): delayed terminal h3c-batch-updated for batch A must not overwrite active batch B.
    host.serverBatch = {
      id: 'batch-b',
      sequence: 'seq-a',
      state: 'running',
      total_steps: 3,
      current_index: 0,
      completed_steps: 0,
      current_prompt_id: 'bp-b1',
      error: null,
    };
    const schedulesBefore = schedules.length;
    mock.emit('h3c-batch-updated', {
      batch_id: 'batch-a',
      sequence: 'seq-a',
      state: 'failed',
      error: {code: 'execution_error', message: 'Old batch A failed'},
    });
    assert.equal(host.serverBatch?.id, 'batch-b');
    assert.equal(host.serverBatch?.state, 'running');
    assert.equal(schedules.length, schedulesBefore);
    mock.emit('h3c-batch-updated', {
      batch_id: 'batch-a',
      sequence: 'seq-a',
      state: 'cancelled',
      error: {code: 'interrupted', message: 'Old batch A interrupted'},
    });
    assert.equal(host.serverBatch?.id, 'batch-b');
    assert.equal(host.serverBatch?.state, 'running');

    // 12) Regression (Final Review): direct single-clip execution_error and execution_interrupted while paused show BOTH notices and keep warn styling.
    host.serverBatch = {
      id: 'srv-paused-err',
      sequence: 'seq-a',
      state: 'paused',
      mode: 'unrendered',
      total_steps: 4,
      current_index: 1,
      completed_steps: 1,
      current_prompt_id: null,
      pause_requested: false,
      pause_reason: 'user_paused',
      error: null,
    };
    await host.queue(1, 1);
    mock.emit('execution_start', {prompt_id: 'direct-1'});
    mock.emit('execution_error', {prompt_id: 'direct-1', node_id: '9', node_type: 'Sampler', exception_message: 'Direct boom'});
    mock.emit('executing', null);
    assert.match(host.progress(), /Direct boom/);
    assert.match(host.progress(), /Batch paused/);
    assert.equal(host.face.progressEl.classList.contains('h3ct-face-warn'), true);

    await host.queue(1, 1);
    mock.emit('execution_start', {prompt_id: 'direct-1'});
    mock.emit('execution_interrupted', {prompt_id: 'direct-1'});
    mock.emit('executing', null);
    assert.match(host.progress(), /Stopped/i);
    assert.match(host.progress(), /Batch paused/);
    assert.equal(host.face.progressEl.classList.contains('h3ct-face-warn'), true);

    // 13) onExecuted status.rendering & serverBatch.current_step populate runningBridge()/runningBox()/progress().
    host.serverBatch = null;
    host.requested = null;
    host.requestedBridge = null;
    host.activeRendering = null;
    node.onExecuted({h3c_timeline: [{ok: true, rendering: {kind: 'bridge', id: 'b2', index: 2, mode: 'flf2va'}}]});
    assert.equal(host.runningBridge(), 'b2');
    assert.equal(host.runningBox(), null);

    // Direct bridge run shows bridge progress string
    await host.queue(1, null, 'b2');
    mock.emit('execution_start', {prompt_id: 'direct-1'});
    mock.emit('progress', {prompt_id: 'direct-1', value: 3, max: 8});
    assert.match(host.progress(), /Rendering bridge before clip 2 · step 3 of 8/);
    mock.emit('execution_success', {prompt_id: 'direct-1'});
    assert.equal(host.runningBridge(), null);
    assert.equal(host.activeRendering, null);

    // Active serverBatch current_step exposes runningBridge() and runningLayer()
    host.serverBatch = {
      id: 'srv-bridge-step',
      sequence: 'seq-a',
      state: 'running',
      current_step: {kind: 'bridge', id: 'b2', number: 2, label: 'Bridge 1→2'},
    };
    assert.equal(host.runningBridge(), 'b2');
    assert.equal(host.runningBox(), null);
    host.serverBatch = {
      id: 'srv-layer-step',
      sequence: 'seq-a',
      state: 'running',
      current_step: {kind: 'layer', id: 'l1', box_id: 'b1', box_number: 1, label: 'Clip 1 · Video A'},
    };
    assert.equal(host.runningBridge(), null);
    assert.equal(host.runningBox(), 1);
    assert.equal(host.runningLayer(), 'l1');

    // 14) onRemoved calls feed.close() without cancelling server batch.
    let feedClosed = 0;
    host.feed = {close() { feedClosed += 1; }, stop() {}};
    host.serverBatch = {id: 'srv-keep', sequence: 'seq-a', state: 'running'};
    mock.fetchCalls.length = 0;
    node.onRemoved();
    assert.equal(feedClosed, 1);
    assert.equal(mock.fetchCalls.some((c) => c.url.includes('/cancel')), false);
  } finally {
    if (!host.removed) node.onRemoved?.();
  }
});

test('rerender_all mode resolves done clips/layers/bridges, preserves seeds by default, and wires editor.queue()', async () => {
  const body = setupDialogDom();
  const plan = {
    ok: true,
    order: ['b1', 'b2', 'b3'],
    unrendered_count: 0,
    outdated_items: [],
    rendered_items: [
      {key: 'box:b1', kind: 'box', id: 'b1', number: 1, label: 'Clip 1', reason: '', deferred: false},
      {key: 'layer:l1', kind: 'layer', id: 'l1', box_id: 'b1', box_number: 1, label: 'Clip 1 · Video A', reason: '', deferred: false},
      {key: 'box:b2', kind: 'box', id: 'b2', number: 2, label: 'Clip 2', reason: '', deferred: false},
      {key: 'box:b3', kind: 'box', id: 'b3', number: 3, label: 'Clip 3', reason: '', deferred: false},
    ],
    box_meta: {
      b1: {
        id: 'b1', number: 1, status: 'done', reason: '', deferred: false,
        following_id: 'b2', incompatible_rebuild: false, incompatible_reason: '',
        required_continuations: [], upstream_prerequisites: [],
        memory_loop_dependents: [{id: 'b3', number: 3, kind: 'loop', reason: 'Loops to Clip 1'}],
      },
      b2: {
        id: 'b2', number: 2, status: 'done', reason: '', deferred: false,
        following_id: null, incompatible_rebuild: false, incompatible_reason: '',
        required_continuations: [], upstream_prerequisites: [], memory_loop_dependents: [],
      },
      b3: {
        id: 'b3', number: 3, status: 'done', reason: '', deferred: false,
        following_id: null, incompatible_rebuild: false, incompatible_reason: '',
        required_continuations: [], upstream_prerequisites: [], memory_loop_dependents: [],
      },
    },
    layers_meta: [
      {id: 'l1', box_id: 'b1', box_number: 1, label: 'A', status: 'done', reason: ''},
    ],
    bridges_meta: [
      {id: 'b3', number: 3, prev_id: 'b2', mode: 'insert', status: 'done', can_auto_render: false, is_replacement: false, has_selected_candidate: false},
    ],
  };

  // 1) Pure resolveBatchSteps in selectableDone mode: all selected -> unfreeze_ending=true on b1, bridge affected.
  const resolvedAll = resolveBatchSteps(
    plan,
    ['box:b1', 'layer:l1', 'box:b2', 'box:b3'],
    {selectableDone: true, includeRenderedBridges: true},
  );
  assert.deepEqual(
    resolvedAll.steps.map((s) => [s.kind, s.id, s.role, s.unfreeze_ending ?? null, s.defer_full_video]),
    [
      ['box', 'b1', 'rerender', true, true],
      ['layer', 'l1', 'rerender', null, true],
      ['box', 'b2', 'rerender', false, true],
      ['box', 'b3', 'rerender', false, true],
      ['bridge', 'b3', 'affected', null, false],
    ],
  );
  assert.deepEqual(resolvedAll.locked_required, {});

  // Unchecking b3 (loop dependent of b1) does NOT silently re-add b3; instead reports soft warning.
  const resolvedWithoutB3 = resolveBatchSteps(
    plan,
    ['box:b1'],
    {selectableDone: true, includeRenderedBridges: false},
  );
  assert.deepEqual(resolvedWithoutB3.steps.map((s) => [s.id, s.unfreeze_ending]), [['b1', false]]);
  assert.match(resolvedWithoutB3.soft_warnings.b3?.message ?? '', /May remain outdated after Clip 1/);

  // 2) openBatchRenderDialog({mode: 'rerender_all'}): Keep current seeds defaults ON, stamps keep_seed: true.
  const pKeep = openBatchRenderDialog({plan, mode: 'rerender_all', mount: body});
  let dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  assert.match(dialog.textContent, /Re-render all clips\?/);
  const keepCb = findAll(dialog, (n) => n.tagName === 'INPUT' && n.dataset?.option === 'keep-seeds')[0];
  assert.ok(keepCb);
  assert.equal(keepCb.checked, true);
  buttonNamed(dialog, 'Re-render 5 in order').click();
  const resKeep = await pKeep;
  assert.equal(resKeep.action, 'render');
  assert.equal(resKeep.keepSeeds, true);
  assert.equal(resKeep.steps[0].keep_seed, true);
  assert.equal(resKeep.steps[1].keep_seed, true);
  assert.equal(resKeep.steps[4].keep_seed, undefined);

  // Unchecking Keep current seeds omits keep_seed on returned steps.
  const pReroll = openBatchRenderDialog({plan, mode: 'rerender_all', mount: body});
  dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  const keepCb2 = findAll(dialog, (n) => n.tagName === 'INPUT' && n.dataset?.option === 'keep-seeds')[0];
  keepCb2.checked = false;
  keepCb2.fire('change');
  buttonNamed(dialog, 'Re-render 5 in order').click();
  const resReroll = await pReroll;
  assert.equal(resReroll.action, 'render');
  assert.equal(resReroll.keepSeeds, false);
  assert.equal(resReroll.steps[0].keep_seed, undefined);

  // 3) prepareBatchStep respects step.keep_seed === true for randomized box & layer, still rolls if seed == null.
  const randState = {
    version: 1,
    boxes: [
      {
        id: 'b1', frames: 39, prompt: 'One', seed: 777, seed_mode: 'randomize',
        layers: [{id: 'l1', prompt: 'Alt', seed: 888, seed_mode: 'randomize'}],
      },
      {id: 'b2', frames: 39, prompt: 'Two', seed: null, seed_mode: 'randomize'},
    ],
  };
  const prepBox = prepareBatchStep({state: randState, step: {kind: 'box', id: 'b1', number: 1, keep_seed: true}, nextSeed: () => 9999});
  assert.equal(randState.boxes[0].seed, 777);
  assert.equal(prepBox.changed, false);
  const prepLayer = prepareBatchStep({state: randState, step: {kind: 'layer', id: 'l1', box_id: 'b1', box_number: 1, keep_seed: true}, nextSeed: () => 9999});
  assert.equal(randState.boxes[0].layers[0].seed, 888);
  assert.equal(prepLayer.changed, false);
  const prepNull = prepareBatchStep({state: randState, step: {kind: 'box', id: 'b2', number: 2, keep_seed: true}, nextSeed: () => 5555});
  assert.equal(randState.boxes[1].seed, 5555);
  assert.equal(prepNull.changed, true);

  // 4) editor.queue() when all rendered calls batchPreflight({includeAll: true}), opens dialog, submits steps with keep_seed.
  const doc = {
    version: 1,
    boxes: [
      {id: 'b1', frames: 39, prompt: 'One', seed: 10, seed_mode: 'randomize', layers: [{id: 'l1', prompt: 'Alt', seed: 11}]},
      {id: 'b2', frames: 39, prompt: 'Two', seed: 20, seed_mode: 'randomize'},
      {id: 'b3', frames: 39, prompt: 'Three', seed: 30, cut: true},
    ],
    bridges: [{before: 'b3', mode: 'insert', frames: 34, prompt: 'Bridge', seed: 99}],
  };
  const preflightArgs = [];
  const {editor, calls} = makeEditor(doc, {
    batchPreflight: async (opts) => {
      calls.preflight += 1;
      preflightArgs.push(opts);
      return {plan, snapshot: 'snap-all', isUnchanged: () => true};
    },
  });
  editor.setStatus({
    ok: true,
    message: '3/3 done',
    boxes: [
      {id: 'b1', status: 'done', videos: [{id: 'l1', status: 'done'}]},
      {id: 'b2', status: 'done'},
      {id: 'b3', status: 'done'},
    ],
    bridges: [{box: 'b3', status: 'done', mode: 'insert'}],
  });
  assert.equal(editor.renderButton.textContent, 'Re-render all');
  assert.equal(editor.renderButton.disabled, false);

  const qPromise = editor.queue();
  await flushMicrotasks();
  dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  assert.ok(dialog);
  assert.match(dialog.textContent, /Re-render all clips\?/);
  buttonNamed(dialog, 'Re-render 5 in order').click();
  await qPromise;
  assert.deepEqual(preflightArgs, [{includeAll: true}]);
  assert.equal(calls.queueSteps.length, 1);
  assert.deepEqual(calls.queueSteps[0].map((s) => [s.kind, s.id, s.role, Boolean(s.keep_seed)]), [
    ['box', 'b1', 'rerender', true],
    ['layer', 'l1', 'rerender', true],
    ['box', 'b2', 'rerender', true],
    ['box', 'b3', 'rerender', true],
    ['bridge', 'b3', 'affected', false],
  ]);

  // 5) rerender_all dialog exposes per-bridge checkboxes, Select none -> 0 steps (primary disabled),
  //    and selecting only the bridge queues a standalone bridge rerender.
  const pSelectNone = openBatchRenderDialog({plan, mode: 'rerender_all', mount: body});
  dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  const bridgeCb = findAll(dialog, (n) => n.tagName === 'INPUT' && n.dataset?.key === 'bridge:b3')[0];
  assert.ok(bridgeCb, 'rerender_all must render a checkbox for rendered bridge b3');
  assert.equal(bridgeCb.checked, true);
  assert.equal(bridgeCb.disabled, true, 'bridge checkbox is locked while adjacent clip is checked');
  buttonNamed(dialog, 'Select none').click();
  const bridgeCbAfterNone = findAll(dialog, (n) => n.tagName === 'INPUT' && n.dataset?.key === 'bridge:b3')[0];
  assert.equal(bridgeCbAfterNone.checked, false);
  assert.equal(bridgeCbAfterNone.disabled, false);
  const primaryAfterNone = buttonNamed(dialog, 'Re-render 0 in order');
  assert.equal(primaryAfterNone.disabled, true, 'Select none must disable primary button with 0 steps');
  bridgeCbAfterNone.checked = true;
  bridgeCbAfterNone.fire('change');
  const primaryBridgeOnly = buttonNamed(dialog, 'Re-render 1 in order');
  assert.equal(primaryBridgeOnly.disabled, false);
  primaryBridgeOnly.click();
  const resBridgeOnly = await pSelectNone;
  assert.equal(resBridgeOnly.action, 'render');
  assert.deepEqual(resBridgeOnly.steps.map((s) => [s.kind, s.id, s.role]), [['bridge', 'b3', 'rerender']]);
});

test('outdated mode renders Keep current seeds unchecked by default and attaches keep_seed when checked', async () => {
  const body = setupDialogDom();
  const plan = {
    ...makePlan({
      order: ['b1', 'b2'],
      boxes: [
        {id: 'b1', number: 1, frames: 72, status: 'outdated', reason: 'Prompt changed'},
        {id: 'b2', number: 2, frames: 48, status: 'pending'},
      ],
      layers: [
        {id: 'l1', box_id: 'b1', box_number: 1, label: 'A', status: 'outdated', reason: 'Prompt changed'},
      ],
      bridges: [
        {id: 'b2', number: 2, prev_id: 'b1', mode: 'insert', frames: 24, status: 'pending', can_auto_render: true, is_replacement: false},
      ],
    }),
    fps: 24,
  };

  // Default in outdated mode: Keep current seeds is visible and unchecked -> no keep_seed on steps.
  const pDefault = openBatchRenderDialog({plan, mount: body});
  let dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  const keepCbDefault = findAll(dialog, (n) => n.tagName === 'INPUT' && n.dataset?.option === 'keep-seeds')[0];
  assert.ok(keepCbDefault, 'outdated mode must render Keep current seeds checkbox');
  assert.equal(keepCbDefault.checked, false, 'outdated mode must default Keep current seeds to unchecked');
  buttonNamed(dialog, 'Render 4 in order').click();
  const resDefault = await pDefault;
  assert.equal(resDefault.action, 'render');
  assert.equal(resDefault.keepSeeds, false);
  assert.equal(resDefault.steps.some((s) => s.keep_seed === true), false);

  // Checking Keep current seeds in outdated mode attaches keep_seed: true to box & layer steps, not bridge steps.
  const pChecked = openBatchRenderDialog({plan, mount: body});
  dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  const keepCb = findAll(dialog, (n) => n.tagName === 'INPUT' && n.dataset?.option === 'keep-seeds')[0];
  keepCb.checked = true;
  keepCb.fire('change');
  buttonNamed(dialog, 'Render 4 in order').click();
  const resChecked = await pChecked;
  assert.equal(resChecked.action, 'render');
  assert.equal(resChecked.keepSeeds, true);
  assert.deepEqual(
    resChecked.steps.map((s) => [s.kind, s.id, Boolean(s.keep_seed)]),
    [
      ['box', 'b1', true],
      ['layer', 'l1', true],
      ['box', 'b2', true],
      ['bridge', 'b2', false],
    ],
  );
});

test('batch dialog displays per-item cost and updates aggregate workload summary live', async () => {
  assert.equal(formatBatchDuration(0), '0.0s');
  assert.equal(formatBatchDuration(4.5), '4.5s');
  assert.equal(formatBatchDuration(72.5), '1m 12.5s');

  const body = setupDialogDom();
  const plan = {
    ...makePlan({
      order: ['b1', 'b2'],
      boxes: [
        {id: 'b1', number: 1, frames: 96, status: 'outdated', reason: 'Prompt changed'},
        {id: 'b2', number: 2, frames: 48, status: 'outdated', reason: 'Seed changed'},
      ],
      layers: [
        {id: 'l1', box_id: 'b1', box_number: 1, label: 'A', status: 'outdated', reason: 'Layer prompt changed'},
      ],
    }),
    fps: 24,
  };

  assert.equal(itemFrameCount({kind: 'box', id: 'b1'}, plan), 96);
  assert.equal(itemFrameCount({kind: 'layer', id: 'l1', box_id: 'b1'}, plan), 96);
  assert.deepEqual(
    summarizeBatchWorkload(plan, [
      {kind: 'box', id: 'b1'},
      {kind: 'layer', id: 'l1', box_id: 'b1'},
      {kind: 'box', id: 'b2'},
    ]),
    {stepCount: 3, totalFrames: 240, knownFrameSteps: 3, fps: 24, totalSeconds: 10},
  );

  const p = openBatchRenderDialog({plan, mount: body});
  const dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  const costs = findAll(dialog, (n) => n.classList?.contains?.('h3cb-item-cost')).map((n) => n.textContent);
  assert.deepEqual(costs, ['96 frames · 4.0s', '48 frames · 2.0s', '96 frames · 4.0s']);

  const summary = findAll(dialog, (n) => n.dataset?.role === 'workload-summary')[0];
  assert.ok(summary);
  assert.equal(summary.textContent, '3 steps · 240 frames · 10.0s video');

  // Unchecking Clip 2 updates summary immediately to 2 steps, 192 frames, 8.0s video.
  const b2Cb = findAll(dialog, (n) => n.tagName === 'INPUT' && n.dataset?.key === 'box:b2')[0];
  b2Cb.checked = false;
  b2Cb.fire('change');
  assert.equal(summary.textContent, '2 steps · 192 frames · 8.0s video');

  // Select none updates summary to 0 steps selected.
  buttonNamed(dialog, 'Select none').click();
  assert.equal(summary.textContent, '0 steps selected');

  // Select all restores 3 steps, 240 frames, 10.0s video.
  buttonNamed(dialog, 'Select all').click();
  assert.equal(summary.textContent, '3 steps · 240 frames · 10.0s video');

  buttonNamed(dialog, 'Cancel').click();
  await p;
});

test('TimelineFace shows Retry failed, Continue remaining, and Dismiss on recoverable failures and hides them when managed or active', async () => {
  setupDialogDom();
  const {editor} = makeEditor({version: 1, boxes: [{id: 'b1', frames: 39, prompt: 'One', seed: 1}]});
  let retried = 0;
  let continued = 0;
  let dismissed = 0;
  const face = new TimelineFace({
    open() {},
    renderNext() {},
    renderAll() {},
    editor,
    retryFailedBatch: () => { retried += 1; },
    continueRemainingBatch: () => { continued += 1; },
    dismissBatchNotice: () => { dismissed += 1; },
  });

  // Idle -> recovery buttons hidden.
  face.update({summary: '1 clip', progress: '', allLabel: '▶ Render', canRender: true, batchState: null});
  assert.equal(face.retryBatchButton.hidden, true);
  assert.equal(face.continueBatchButton.hidden, true);
  assert.equal(face.dismissBatchButton.hidden, true);

  // Failed -> all 3 recovery buttons visible and wired.
  face.update({
    summary: '1 clip',
    progress: 'Batch failed (Clip 3: Out of memory) · 5 runs remaining.',
    allLabel: '▶ Render',
    canRender: true,
    batchState: {id: 'b-fail', state: 'failed', current_index: 2, error: {code: 'execution_error', message: 'Out of memory'}},
  });
  assert.equal(face.retryBatchButton.hidden, false);
  assert.equal(face.continueBatchButton.hidden, false);
  assert.equal(face.dismissBatchButton.hidden, false);
  assert.equal(face.progressEl.classList.contains('h3ct-face-warn'), true);
  face.retryBatchButton.click();
  await flushMicrotasks();
  face.continueBatchButton.click();
  await flushMicrotasks();
  face.dismissBatchButton.click();
  assert.equal(retried, 1);
  assert.equal(continued, 1);
  assert.equal(dismissed, 1);

  // Interrupted cancelled -> all 3 recovery buttons visible.
  face.update({
    summary: '1 clip',
    progress: 'Batch stopped (the running prompt was interrupted) · 2 runs remaining.',
    allLabel: '▶ Render',
    canRender: true,
    batchState: {id: 'b-int', state: 'cancelled', error: {code: 'interrupted'}},
  });
  assert.equal(face.retryBatchButton.hidden, false);
  assert.equal(face.continueBatchButton.hidden, false);
  assert.equal(face.dismissBatchButton.hidden, false);

  // User-initiated cancel -> recovery buttons hidden.
  face.update({
    summary: '1 clip',
    progress: '',
    allLabel: '▶ Render',
    canRender: true,
    batchState: {id: 'b-can', state: 'cancelled', error: {code: 'cancelled'}},
  });
  assert.equal(face.retryBatchButton.hidden, true);
  assert.equal(face.continueBatchButton.hidden, true);
  assert.equal(face.dismissBatchButton.hidden, true);

  // Managed workflow (managed: true) -> recovery buttons hidden even when failed.
  face.update({
    summary: '1 clip',
    progress: 'Batch failed (Clip 3: Out of memory) · 5 runs remaining.',
    allLabel: '▶ Render',
    canRender: true,
    managed: true,
    batchState: {id: 'b-fail', state: 'failed', error: {code: 'execution_error'}},
  });
  assert.equal(face.retryBatchButton.hidden, true);
  assert.equal(face.continueBatchButton.hidden, true);
  assert.equal(face.dismissBatchButton.hidden, true);
});

test('TimelineHost retryFailedBatch, continueRemainingBatch, and dismissBatchNotice recover and clear failed batches', async () => {
  setupDialogDom();
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  globalThis.window ??= globalThis;
  globalThis.window.addEventListener ??= () => {};
  globalThis.window.removeEventListener ??= () => {};
  const mock = globalThis.__h3cBatchHostMock;
  const {TimelineHost} = await import('../../web/h3c_timeline.js');
  const {studio} = await import('../../web/h3c_studio.mjs');
  const ext = mock.extensions.find((item) => item.name === 'h3c.timeline');
  const jsonResp = (status, body) => ({
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
    text: async () => JSON.stringify(body),
  });

  const timelineText = JSON.stringify({
    version: 1,
    boxes: [
      {id: 'b1', frames: 39, prompt: 'One', seed: 1},
      {id: 'b2', frames: 39, prompt: 'Two', seed: 2},
      {id: 'b3', frames: 39, prompt: 'Three', seed: 3},
    ],
  });
  const widgets = [
    {name: 'name', value: 'seq-rec'},
    {name: 'context_frames', value: 39},
    {name: 'timeline', value: timelineText},
  ];
  const node = {
    id: 1,
    type: 'H3C_Timeline',
    title: 'Timeline',
    properties: {},
    size: [420, 200],
    widgets,
    outputs: [{name: 'video', links: [1]}],
    inputs: [],
    addWidget(type, name, value, callback, options = {}) {
      const w = {type, name, value, callback, options: {...options}};
      widgets.push(w);
      return w;
    },
    addDOMWidget(name, type, element, options = {}) {
      return {name, type, element, options: {...options}};
    },
    setDirtyCanvas() {},
  };
  mock.rootGraph = {id: 'g-rec', _nodes: [node], getNodeById: (id) => (id === 1 ? node : null), links: {1: {id: 1, origin_id: 1}}};
  node.graph = mock.rootGraph;
  const origGraphToPrompt = mock.graphToPrompt;
  mock.graphToPrompt = async () => ({
    workflow: {nodes: [{id: 1, type: 'H3C_Timeline'}]},
    output: {
      '1': {class_type: 'H3C_Timeline', inputs: {name: 'seq-rec', context_frames: 39, timeline: timelineText}},
      '2': {class_type: 'H3C_SaveSegment', inputs: {images: ['1', 0]}},
    },
  });

  const createdPayloads = [];
  const fullFailedBatch = {
    id: 'srv-fail-1',
    sequence: 'seq-rec',
    state: 'failed',
    mode: 'steps',
    total_steps: 3,
    current_index: 1,
    completed_steps: 1,
    current_label: 'Clip 2',
    error: {code: 'execution_error', message: 'CUDA OOM'},
    finished: 1000,
    updated: 1000,
    steps: [
      {index: 0, kind: 'box', id: 'b1', number: 1, label: 'Clip 1', state: 'succeeded', defer_full_video: true},
      {index: 1, kind: 'box', id: 'b2', number: 2, label: 'Clip 2', role: 'outdated', keep_seed: true, state: 'failed', defer_full_video: true},
      {index: 2, kind: 'box', id: 'b3', number: 3, label: 'Clip 3', role: 'unrendered', keep_seed: true, state: 'pending', defer_full_video: false},
    ],
  };

  mock.fetchImpl = async (url, init = {}) => {
    if (url === '/object_info') {
      return jsonResp(200, {H3C_SaveSegment: {output_node: true}});
    }
    if (url === '/h3c/timeline/batches/srv-fail-1' && (!init.method || init.method === 'GET')) {
      return jsonResp(200, {ok: true, batch: fullFailedBatch});
    }
    if (url === '/h3c/timeline/batches' && init.method === 'POST') {
      const parsed = JSON.parse(init.body);
      createdPayloads.push(parsed);
      return jsonResp(201, {
        ok: true,
        batch: {
          id: 'srv-retry-2',
          sequence: 'seq-rec',
          state: 'running',
          mode: parsed.mode,
          total_steps: parsed.steps.length,
          current_index: 0,
          completed_steps: 0,
          current_label: parsed.steps[0]?.label ?? 'Clip 2',
          steps: parsed.steps,
        },
      });
    }
    if (url.startsWith('/h3c/timeline/batches?')) {
      return jsonResp(200, {ok: true, batches: [fullFailedBatch], active_batch_id: null, sequence_prompts: []});
    }
    if (url === '/h3c/timeline/status') {
      return jsonResp(200, {ok: true, boxes: [{id: 'b1', status: 'done'}, {id: 'b2', status: 'pending'}, {id: 'b3', status: 'pending'}]});
    }
    return jsonResp(200, {ok: true});
  };

  const host = new TimelineHost(node);
  try {
    // 1) Failed summary without steps -> retryFailedBatch fetches full batch via getBatch and requeues from current_index=1.
    host.serverBatch = {
      id: 'srv-fail-1',
      sequence: 'seq-rec',
      state: 'failed',
      mode: 'steps',
      total_steps: 3,
      current_index: 1,
      completed_steps: 1,
      current_label: 'Clip 2',
      error: {code: 'execution_error', message: 'CUDA OOM'},
      finished: 1000,
    };
    host._refreshBatchUi();
    assert.equal(host.face.retryBatchButton.hidden, false);
    assert.equal(host.face.continueBatchButton.hidden, false);
    assert.equal(host.face.dismissBatchButton.hidden, false);

    await host.retryFailedBatch();
    assert.equal(createdPayloads.length, 1);
    assert.equal(createdPayloads[0].mode, 'steps');
    assert.deepEqual(
      createdPayloads[0].steps.map((s) => [s.kind, s.id, Boolean(s.keep_seed), s.defer_full_video]),
      [
        ['box', 'b2', true, true],
        ['box', 'b3', true, false],
      ],
    );
    assert.equal(host.serverBatch?.id, 'srv-retry-2');
    assert.equal(host.face.retryBatchButton.hidden, true);

    // 2) Dismiss hides warning & recovery buttons, and syncServerBatch does not resurrect the dismissed batch.
    host.serverBatch = {...fullFailedBatch};
    host._refreshBatchUi();
    assert.equal(host.face.dismissBatchButton.hidden, false);
    host.dismissBatchNotice();
    assert.equal(host.serverBatch, null);
    assert.equal(host.face.dismissBatchButton.hidden, true);
    assert.equal(host.face.retryBatchButton.hidden, true);
    await host.syncServerBatch();
    assert.equal(host.serverBatch, null, 'dismissed terminal batch must stay hidden across syncServerBatch');

    // 3) continueRemainingBatch invokes editor.queue() for a fresh preflight.
    let queueCalls = 0;
    const origQueue = host.editor.queue.bind(host.editor);
    host.editor.queue = async () => { queueCalls += 1; };
    await host.continueRemainingBatch();
    assert.equal(queueCalls, 1);
    host.editor.queue = origQueue;

    // 4) Studio activity bar shows Retry failed / Continue remaining / Dismiss on failed batch,
    //    hides them when projectAttached === true, and collapses when dismissed.
    const st = studio();
    st.host = host;
    st.root.hidden = false;
    try {
      host.serverBatch = {...fullFailedBatch};
      st.refresh();
      assert.equal(st.retryBatchButton.hidden, false);
      assert.equal(st.continueBatchButton.hidden, false);
      assert.equal(st.dismissBatchButton.hidden, false);
      assert.equal(st.activity.classList.contains('h3cx-empty'), false);

      host.editor.host.projectAttached = true;
      st.refresh();
      assert.equal(st.retryBatchButton.hidden, true);
      assert.equal(st.continueBatchButton.hidden, true);
      assert.equal(st.dismissBatchButton.hidden, true);

      host.editor.host.projectAttached = false;
      st.refresh();
      assert.equal(st.retryBatchButton.hidden, false);
      st.dismissBatchButton.dispatchEvent({type: 'click', target: st.dismissBatchButton, preventDefault() {}, stopPropagation() {}});
      st.refresh();
      assert.equal(st.retryBatchButton.hidden, true);
      assert.equal(st.continueBatchButton.hidden, true);
      assert.equal(st.dismissBatchButton.hidden, true);
      assert.equal(st.activity.classList.contains('h3cx-empty'), true);
    } finally {
      st.host = null;
      st.root.hidden = true;
    }
  } finally {
    mock.graphToPrompt = origGraphToPrompt;
    if (!host.removed) node.onRemoved?.();
  }
});
