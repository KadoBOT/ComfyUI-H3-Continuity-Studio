import test from 'node:test';
import assert from 'node:assert/strict';
import { findAll, installDom } from './fake_dom.mjs';
import {
  applyExtendClipToTimeline,
  canGenerativeExtend,
  planGenerativeExtend,
  specFingerprint,
  ticksForFrames,
  toBoxSpec,
  tokensForFrames,
} from '../../web/h3c_generative_extend.mjs';
import { ProjectSession } from '../../web/h3c_project.mjs';
import { TimelineEditor } from '../../web/h3c_timeline_editor.mjs';
import { Studio } from '../../web/h3c_studio.mjs';
import { openBatchRenderDialog } from '../../web/h3c_batch_render.mjs';
import {
  EXTEND_HEAD_TOOLTIP,
  formatExtendButtonTooltip,
  formatPendingExtendBadge,
  openExtendDialog,
} from '../../web/h3c_extend_dialog.mjs';

function setupFullDom() {
  installDom();
  const body = document.createElement('body');
  const docEl = document.createElement('html');
  document.body = body;
  document.documentElement = docEl;
  const proto = Object.getPrototypeOf(document.createElement('div'));
  Object.defineProperty(proto, 'isConnected', {
    configurable: true,
    get() {
      let cur = this;
      while (cur) {
        if (cur === document.body || cur === document.head) return true;
        cur = cur.parentNode;
      }
      return false;
    },
  });
  proto.getBoundingClientRect ??= () => ({ left: 0, top: 0, right: 1200, bottom: 700, width: 1200, height: 700 });
  proto.getClientRects ??= () => [proto.getBoundingClientRect()];
  proto.setCustomValidity ??= () => {};
  proto.checkValidity ??= () => true;
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
  proto.focus ??= function focus() { document.activeElement = this; };
  proto.blur ??= function blur() { if (document.activeElement === this) document.activeElement = null; };
  proto.showModal ??= function showModal() { this.open = true; };
  proto.close ??= function close(value) {
    if (value !== undefined) this.returnValue = String(value);
    if (!this.open) return;
    this.open = false;
    this.dispatchEvent({ type: 'close', bubbles: false, preventDefault() {}, stopPropagation() {} });
  };
  proto.insertBefore ??= function insertBefore(node, ref) {
    node.remove();
    const at = ref ? this.childNodes.indexOf(ref) : -1;
    if (at >= 0) this.childNodes.splice(at, 0, node);
    else this.childNodes.push(node);
    node.parentNode = this;
    return node;
  };
  proto.click = function click() {
    if (!this.disabled) {
      this.dispatchEvent({ type: 'click', target: this, bubbles: true, button: 0, preventDefault() {}, stopPropagation() {} });
    }
  };
  proto.matches ??= function matches(selector) {
    const tag = this.tagName?.toLowerCase() ?? '';
    return selector.split(',').some((raw) => {
      const s = raw.trim();
      if (!s) return false;
      let rest = s;
      const attrs = [];
      rest = rest.replace(/\[([^\]=]+)(?:=(?:"([^"]*)"|'([^']*)'|([^\]]*)))?\]/g, (_, name, v1, v2, v3) => {
        attrs.push([name.trim(), v1 ?? v2 ?? v3 ?? null]);
        return '';
      });
      const classes = [];
      rest = rest.replace(/\.([a-zA-Z0-9_-]+)/g, (_, cls) => {
        classes.push(cls);
        return '';
      });
      const wantTag = rest.trim().toLowerCase();
      if (wantTag && wantTag !== '*' && wantTag !== tag) return false;
      for (const cls of classes) {
        if (!this.classList?.contains(cls)) return false;
      }
      for (const [name, expected] of attrs) {
        const actual = this.getAttribute?.(name);
        if (actual == null) return false;
        if (expected !== null && actual !== expected) return false;
      }
      return Boolean(wantTag || classes.length || attrs.length);
    });
  };
  proto.closest ??= function closest(selector) {
    let cur = this;
    while (cur) {
      if (typeof cur.matches === 'function' && cur.matches(selector)) return cur;
      cur = cur.parentNode;
    }
    return null;
  };
  proto.querySelectorAll ??= function querySelectorAll(selector) {
    return findAll(this, (n) => n !== this && typeof n.matches === 'function' && n.matches(selector));
  };
  proto.querySelector ??= function querySelector(selector) {
    return this.querySelectorAll(selector)[0] ?? null;
  };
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
  const docListeners = new Map();
  document.addEventListener = (type, fn) => {
    if (!docListeners.has(type)) docListeners.set(type, new Set());
    docListeners.get(type).add(fn);
  };
  document.removeEventListener = (type, fn) => {
    docListeners.get(type)?.delete(fn);
  };
  document.dispatchEvent = (evt) => {
    for (const fn of [...(docListeners.get(evt.type) ?? [])]) fn(evt);
  };
  globalThis.window = globalThis.window ?? {};
  const winListeners = new Map();
  globalThis.window.addEventListener = (type, fn) => {
    if (!winListeners.has(type)) winListeners.set(type, new Set());
    winListeners.get(type).add(fn);
  };
  globalThis.window.removeEventListener = (type, fn) => {
    winListeners.get(type)?.delete(fn);
  };
  globalThis.window.dispatchEvent = (evt) => {
    for (const fn of [...(winListeners.get(evt.type) ?? [])]) fn(evt);
  };
  globalThis.window.innerWidth = 1280;
  globalThis.window.innerHeight = 800;
  globalThis.innerWidth = 1280;
  globalThis.innerHeight = 800;
  globalThis.addEventListener = globalThis.window.addEventListener;
  globalThis.removeEventListener = globalThis.window.removeEventListener;
  const mm = () => ({ matches: false, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} });
  globalThis.matchMedia = mm;
  globalThis.window.matchMedia = mm;
  globalThis.MutationObserver = class { observe() {} disconnect() {} takeRecords() { return []; } };
  globalThis.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
  globalThis.getComputedStyle ??= () => ({ getPropertyValue: () => '' });
  return body;
}

function makeStudioFixture(doc, { statusById = {}, hostOverrides = {} } = {}) {
  setupFullDom();
  let stored = JSON.stringify(doc);
  const calls = { writes: 0, undo: 0, queueSelected: 0, extendClip: [], renderProjectClip: [] };
  const host = {
    read: () => stored,
    write: (text) => { stored = text; calls.writes += 1; },
    context: () => 39,
    connected: () => ({ images: [], audios: [] }),
    viewUrl: (file) => `/view?filename=${file?.filename ?? 'clip.mp4'}`,
    changed: () => {},
    hasVideo: () => true,
    feeding: () => false,
    undoStep: () => { calls.undo += 1; },
    refresh: async () => {},
    queue: async () => {},
    queueSteps: async () => {},
    batchPreflight: async () => ({
      plan: {
        ok: true,
        order: (JSON.parse(stored).boxes ?? []).map((b) => b.id),
        box_meta: Object.fromEntries((JSON.parse(stored).boxes ?? []).map((b, i) => [
          b.id,
          { id: b.id, number: i + 1, frames: b.frames, status: 'outdated', reason: '' },
        ])),
        outdated_items: (JSON.parse(stored).boxes ?? []).map((b, i) => ({
          key: `box:${b.id}`,
          kind: 'box',
          id: b.id,
          number: i + 1,
          label: `Clip ${i + 1}`,
          reason: '',
        })),
        rendered_items: [],
        bridges_meta: [],
        layers_meta: [],
        unrendered_count: 0,
      },
      isUnchanged: () => true,
    }),
    ...hostOverrides,
  };
  const editor = new TimelineEditor(host);
  editor.setStatus({
    ok: true,
    boxes: (doc.boxes ?? []).map((b, i) => ({
      id: b.id,
      index: i,
      status: statusById[b.id] ?? 'done',
      frames: b.frames,
      thumb: { filename: `${b.id}.png` },
    })),
  });
  const et = editor.expandedTimeline;
  document.body.append(et.root);
  et.setActive(true);
  et.render();
  return { editor, et, host, calls, readDoc: () => JSON.parse(stored) };
}

test('planGenerativeExtend matches H3 timing grid, handle reveal, head shift, and guardrails', () => {
  assert.equal(tokensForFrames(39), 12);
  assert.equal(tokensForFrames(73), 22);
  assert.equal(ticksForFrames(39), 65);
  assert.equal(ticksForFrames(73), 122);

  // 1. Handle reveal only (never triggers GPU generation when frames fit inside trim_out)
  const reveal = planGenerativeExtend({
    renderedFrames: 90,
    direction: 'tail',
    deltaFrames: 10,
    trimIn: 0,
    trimOut: 70,
    fresh: true,
  });
  assert.equal(reveal.mode, 'handle_reveal');
  assert.equal(reveal.needs_generation, false);
  assert.equal(reveal.revealed_handle_frames, 10);
  assert.equal(reveal.new_trim_out, 80);
  assert.equal(toBoxSpec(reveal), null);

  // 2. Tail continuation on fresh clip (17k+5 grid)
  const tail = planGenerativeExtend({
    renderedFrames: 90,
    direction: 'tail',
    deltaFrames: 34,
    fresh: true,
    contextFrames: 39,
    prompt: 'camera pushes slowly forward',
  });
  assert.equal(tail.mode, 'tail_continuation');
  assert.equal(tail.needs_generation, true);
  assert.equal(tail.generated_new_frames, 34);
  assert.equal(tail.generated_new_tokens, 10);
  assert.equal(tail.new_box_frames, 124); // 90 + 34 = 124 (17*7 + 5)
  assert.equal(tail.anchor_context_frames, 39);
  assert.equal(tail.run_total_frames, 73);
  assert.equal(tail.run_total_tokens, 22);
  assert.equal(tail.run_audio_ticks, 122);
  const spec = toBoxSpec(tail);
  assert.equal(spec.direction, 'tail');
  assert.equal(spec.prompt, 'camera pushes slowly forward');

  // 3. Head precursor on fresh clip + exact snap mode
  const head = planGenerativeExtend({
    renderedFrames: 90,
    direction: 'head',
    deltaFrames: 20,
    trimIn: 0,
    trimOut: 85,
    fresh: true,
    snapMode: 'exact',
  });
  assert.equal(head.mode, 'head_precursor');
  assert.equal(head.needs_generation, true);
  assert.equal(head.generated_new_frames, 34);
  assert.equal(head.new_box_frames, 124);
  assert.equal(head.head_frame_shift, 34);
  assert.equal(head.new_trim_in, 14);
  assert.equal(head.new_trim_out, 119);

  // 4. Continuing clip blocks generative head pre-extend before frame 0
  assert.throws(() => planGenerativeExtend({
    renderedFrames: 68,
    direction: 'head',
    deltaFrames: 17,
    fresh: false,
  }), /requires a fresh clip/i);

  // 5. Imported / freeze clips block generative extend beyond media
  assert.throws(() => planGenerativeExtend({
    renderedFrames: 90,
    direction: 'tail',
    deltaFrames: 17,
    imported: true,
  }), /imported or freeze-frame/i);

  // 6. Respects 362 default limit and allows 991 with H3C_ContextWindows max_frames
  assert.throws(() => planGenerativeExtend({
    renderedFrames: 345,
    direction: 'tail',
    deltaFrames: 34,
    fresh: true,
    maxFrames: 362,
  }), /exceeds H3 clip limit/i);

  const longPlan = planGenerativeExtend({
    renderedFrames: 345,
    direction: 'tail',
    deltaFrames: 34,
    fresh: true,
    maxFrames: 991,
  });
  assert.equal(longPlan.new_box_frames, 379);
});

test('applyExtendClipToTimeline shifts head coordinates, ripples tracks/markers, and adds clip-edits-1', () => {
  const tl = {
    version: 1,
    tracks: [{ id: 'v1', name: 'V1' }],
    markers: [{ id: 'm1', frame: 90, label: 'Beat' }],
    boxes: [
      {
        id: 'c1',
        track: 'v1',
        start: 0,
        frames: 90,
        prompt: 'Opening shot',
        patches: [{ id: 'p1', in_frame: 10, out_frame: 27, snapped_start: 5, snapped_end: 22, guide_frame: 12 }],
        plate_changes: [{ frame: 20, plate: 'a.png' }],
        previews: [
          { shot: 1, frame: 0, target: { kind: 'first' } },
          { shot: 2, frame: 40, target: { kind: 'shot' } },
        ],
      },
      {
        id: 'c2',
        track: 'v1',
        start: 90,
        frames: 68,
        prompt: 'Second shot',
        memories: [{ box: 'c1', frame: 30 }],
      },
    ],
  };

  const { plan, spec } = applyExtendClipToTimeline(tl, {
    boxId: 'c1',
    direction: 'head',
    deltaFrames: 34,
    ripple: true,
  });

  assert.equal(plan.mode, 'head_precursor');
  assert.equal(tl.boxes[0].frames, 124);
  assert.deepEqual(tl.boxes[0].generative_extend, spec);
  assert.equal(tl.boxes[0].patches[0].in_frame, 44);
  assert.equal(tl.boxes[0].patches[0].out_frame, 61);
  assert.equal(tl.boxes[0].patches[0].guide_frame, 46);
  assert.equal(tl.boxes[0].plate_changes[0].frame, 54);
  assert.equal(tl.boxes[0].previews[0].frame, 0); // first-frame preview stays at 0
  assert.equal(tl.boxes[0].previews[1].frame, 74);
  assert.equal(tl.boxes[1].memories[0].frame, 64);
  assert.equal(tl.boxes[1].start, 124); // rippled by +34
  assert.equal(tl.markers[0].frame, 124); // marker rippled by +34
  assert.ok(tl.requires.includes('clip-edits-1'));
});

test('ProjectSession.extendClip saves pending edits, sends expected_revision, installs update, and handles 409 conflict', async () => {
  const server = {
    id: 'proj1',
    profile_sha256: 'prof1',
    revision: 3,
    sequence: 'api_proj1',
    name: 'Film',
    timeline: { boxes: [{ id: 'c1', prompt: 'Original', frames: 90 }] },
    settings: { width: 512 },
    assets: [],
  };
  let local = structuredClone(server);
  const calls = [];
  const statuses = [];
  let forceConflict = false;

  const session = new ProjectSession({
    metadata: { mode: 'attached', id: 'proj1', profile_sha256: 'prof1', revision: 3 },
    read: () => local,
    apply: (val) => { local = structuredClone(val); },
    status: (msg, isConflict) => statuses.push({ msg, isConflict }),
    request: async (path, options = {}) => {
      calls.push({ path, ...options });
      if (options.method === 'PUT') {
        Object.assign(server, structuredClone(options.body), { revision: server.revision + 1 });
        return structuredClone(server);
      }
      if (options.method === 'POST' && path.endsWith('/clips/c1/extend')) {
        if (forceConflict) {
          const err = new Error('Project revision has changed.');
          err.status = 409;
          err.code = 'revision_conflict';
          throw err;
        }
        server.revision += 1;
        server.timeline.boxes[0].frames = 124;
        server.timeline.boxes[0].generative_extend = { direction: 'tail', generated_new_frames: 34 };
        return {
          ...structuredClone(server),
          extend_plan: { direction: 'tail', mode: 'tail_continuation', generated_new_frames: 34, needs_generation: true },
        };
      }
      return structuredClone(server);
    },
  });

  await session.load();
  // Make a local edit first so extendClip must save before extending
  local.timeline.boxes[0].prompt = 'Edited locally';

  const res = await session.extendClip('c1', {
    direction: 'tail',
    delta_frames: 34,
    snap_mode: 'grid',
    carry_audio: true,
    audio_continuation: 'freeze',
  });

  assert.equal(calls.length, 3); // GET load, PUT save, POST extend
  assert.equal(calls[1].method, 'PUT');
  assert.equal(calls[2].method, 'POST');
  assert.equal(calls[2].path, '/h3c/api/v1/projects/proj1/clips/c1/extend');
  assert.equal(calls[2].body.expected_revision, 4);
  assert.equal(calls[2].body.direction, 'tail');
  assert.equal(calls[2].body.delta_frames, 34);
  assert.equal(res.extend_plan.generated_new_frames, 34);
  assert.equal(session.project.revision, 5);
  assert.equal(local.timeline.boxes[0].frames, 124);

  // Now simulate 409 conflict
  forceConflict = true;
  await assert.rejects(
    session.extendClip('c1', { direction: 'tail', delta_frames: 17 }),
    /revision has changed/i,
  );
  assert.ok(session.conflict !== null);
  assert.equal(statuses.at(-1).isConflict, true);
});

test('Clip inspector +Head/+Tail controls, continuing/imported guardrails, and Extend & Render handoff', async () => {
  const doc = {
    version: 1,
    boxes: [
      { id: 'c1', frames: 90, prompt: 'Opening shot' },
      { id: 'c2', frames: 68, prompt: 'Continuing shot' }, // cut: false (continuing)
      { id: 'c3', frames: 90, cut: true, imported: true, prompt: 'Imported clip' },
      { id: 'c4', frames: 68, trim_in: 12, prompt: 'Continuing with trim_in handle' },
    ],
  };
  let batchOpened = 0;
  const { editor, et, readDoc } = makeStudioFixture(doc);
  const origQueueSelected = editor.queueSelected.bind(editor);
  editor.queueSelected = async () => {
    batchOpened += 1;
    return origQueueSelected();
  };

  // 1. Fresh rendered clip c1: both +Head and +Tail enabled
  et.openClipComposer(0, null, et.root);
  const headBtn1 = et._composerEl.querySelector('[data-extend-head="c1"]');
  const tailBtn1 = et._composerEl.querySelector('[data-extend-tail="c1"]');
  assert.ok(headBtn1 && !headBtn1.disabled, '+Head should be enabled on fresh rendered clip');
  assert.ok(tailBtn1 && !tailBtn1.disabled, '+Tail should be enabled on fresh rendered clip');

  // 2. Continuing clip c2 with trim_in === 0: +Head disabled with clear tooltip, +Tail enabled
  et.openClipComposer(1, null, et.root);
  const headBtn2 = et._composerEl.querySelector('[data-extend-head="c2"]');
  const tailBtn2 = et._composerEl.querySelector('[data-extend-tail="c2"]');
  assert.ok(headBtn2 && headBtn2.disabled, '+Head must be disabled on continuing clip without trim_in');
  assert.match(headBtn2.title, /preceding clip/i);
  assert.ok(tailBtn2 && !tailBtn2.disabled, '+Tail should be enabled on continuing clip');

  // 3. Imported clip c3 with no hidden handles: both +Head and +Tail disabled with clear tooltip
  et.openClipComposer(2, null, et.root);
  const headBtn3 = et._composerEl.querySelector('[data-extend-head="c3"]');
  const tailBtn3 = et._composerEl.querySelector('[data-extend-tail="c3"]');
  assert.ok(headBtn3 && headBtn3.disabled);
  assert.ok(tailBtn3 && tailBtn3.disabled);
  assert.match(headBtn3.title, /imported|source media/i);

  // 4. Continuing clip c4 WITH trim_in = 12: +Head enabled for handle reveal only
  et.openClipComposer(3, null, et.root);
  const headBtn4 = et._composerEl.querySelector('[data-extend-head="c4"]');
  assert.ok(headBtn4 && !headBtn4.disabled, '+Head should allow handle reveal when trim_in > 0');

  // 5. Open popover from +Head on c1 and click Extend & Render
  et.openClipComposer(0, null, et.root);
  et._composerEl.querySelector('[data-extend-head="c1"]').click();
  const pop = et.root.querySelector('[data-popover="generative-extend"]');
  assert.ok(pop, 'Generative Extend popover should open');
  assert.ok(pop.querySelector('[data-extend-dir="head"]').classList.contains('is-active'));
  pop.querySelector('[data-extend-preset="17"]').click();
  const promptArea = pop.querySelector('[data-extend-prompt="c1"]');
  promptArea.value = 'lead in motion';
  promptArea.dispatchEvent({ type: 'input' });

  // Confirm Extend (without render first)
  pop.querySelector('[data-extend-confirm="c1"]').click();
  await new Promise((r) => setTimeout(r, 10));

  const updated = readDoc();
  assert.equal(updated.boxes[0].frames, 107); // 90 + 17
  assert.equal(updated.boxes[0].generative_extend.direction, 'head');
  assert.equal(updated.boxes[0].generative_extend.generated_new_frames, 17);
  assert.equal(updated.boxes[0].generative_extend.prompt, 'lead in motion');

  // Verify pending extend badge renders on clip card when clip status is outdated
  editor.setStatus({
    ok: true,
    boxes: updated.boxes.map((b, i) => ({
      id: b.id,
      index: i,
      status: i === 0 ? 'outdated' : 'done',
      frames: b.frames,
    })),
  });
  et.render();
  const cardBadge = et.root.querySelector('[data-extend-badge="c1"]');
  assert.ok(cardBadge, 'Pending extend badge should appear on clip card');
  assert.match(cardBadge.textContent, /Extend Head \+17f/);

  // Opposite-direction extend while head extend is unrendered must reject without mutating state
  await assert.rejects(
    () => editor.extendClip('c1', { direction: 'tail', deltaFrames: 17, andRender: true }),
    /pending "head" generative_extend is unrendered/i,
  );
  assert.equal(readDoc().boxes[0].frames, 107);
  assert.equal(batchOpened, 0);

  // Verify Extend & Render hands off to queueSelected() (coalescing same direction) and opens batch render dialog with clip pre-selected
  const extPromise = editor.extendClip('c1', { direction: 'head', deltaFrames: 17, andRender: true });
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(batchOpened, 1, 'Extend & Render should hand off to queueSelected()');
  const dialog = document.body.querySelector('dialog.h3cb-batch-dialog');
  assert.ok(dialog, 'Batch render dialog should open on Extend & Render');
  const c1Box = dialog.querySelector('input[data-key="box:c1"]');
  assert.ok(c1Box && c1Box.checked, 'Extended clip should be pre-selected in batch render dialog');
  const cancelBtn = findAll(dialog, (n) => n.tagName === 'BUTTON' && n.textContent === 'Cancel')[0];
  cancelBtn.click();
  const res = await extPromise;
  assert.equal(res.ok, true);
  assert.equal(readDoc().boxes[0].frames, 124);
  assert.equal(readDoc().boxes[0].generative_extend.previous_rendered_frames, 90);
  assert.equal(readDoc().boxes[0].generative_extend.generated_new_frames, 34);
  assert.equal(readDoc().boxes[0].generative_extend.head_frame_shift, 34);
});

test('Edge drag trims within rendered bounds and opens Generative Extend popover when dragged past boundary', () => {
  const doc = {
    version: 1,
    boxes: [
      { id: 'c1', frames: 90, trim_out: 70, prompt: 'Opening shot' },
    ],
  };
  const { et, readDoc } = makeStudioFixture(doc);
  const card = et.root.querySelector('[data-clip-id="c1"]');
  assert.ok(card);
  const rightHandle = card.querySelector('[data-trim-edge="right"]');
  assert.ok(rightHandle);

  // 1. Drag inward slightly (-10px): performs non-destructive trim without mutating box.frames
  rightHandle.dispatchEvent({
    type: 'pointerdown',
    button: 0,
    clientX: 200,
    clientY: 50,
    pointerId: 1,
    currentTarget: rightHandle,
    preventDefault() {},
    stopPropagation() {},
  });
  globalThis.window.dispatchEvent({ type: 'pointermove', clientX: 180, clientY: 50, pointerId: 1 });
  globalThis.window.dispatchEvent({ type: 'pointerup', clientX: 180, clientY: 50, pointerId: 1 });

  const afterTrim = readDoc();
  assert.equal(afterTrim.boxes[0].frames, 90, 'Inward trim must not mutate box.frames');
  assert.ok(afterTrim.boxes[0].trim_out < 70, 'Inward trim must reduce trim_out');
  assert.equal(et.root.querySelector('[data-popover="generative-extend"]'), null);

  // 2. Drag far right past rendered boundary: enters Generative Extend preview zone and opens popover on release
  const card2 = et.root.querySelector('[data-clip-id="c1"]');
  const rightHandle2 = card2.querySelector('[data-trim-edge="right"]');
  rightHandle2.dispatchEvent({
    type: 'pointerdown',
    button: 0,
    clientX: 200,
    clientY: 50,
    pointerId: 2,
    currentTarget: rightHandle2,
    preventDefault() {},
    stopPropagation() {},
  });
  globalThis.window.dispatchEvent({ type: 'pointermove', clientX: 900, clientY: 50, pointerId: 2 });
  const previewZone = et.root.querySelector('[data-extend-preview="tail"]');
  assert.ok(previewZone, 'Dragging past rendered tail should display Generative Extend preview zone');
  globalThis.window.dispatchEvent({ type: 'pointerup', clientX: 900, clientY: 50, pointerId: 2 });

  const pop = et.root.querySelector('[data-popover="generative-extend"]');
  assert.ok(pop, 'Releasing in Generative Extend preview zone should open Extend popover');
  assert.ok(pop.querySelector('[data-extend-dir="tail"]').classList.contains('is-active'));
  assert.equal(readDoc().boxes[0].frames, 90, 'Releasing drag should not mutate box.frames before user confirms popover');
});

test('Rendered clip context menu and end-cap popover offer Extend actions', () => {
  const doc = {
    version: 1,
    boxes: [
      { id: 'c1', frames: 90, prompt: 'Opening shot' },
    ],
  };
  const { et } = makeStudioFixture(doc);
  const card = et.root.querySelector('[data-clip-id="c1"]');
  card.dispatchEvent({ type: 'contextmenu', preventDefault() {}, stopPropagation() {} });

  const extHeadItem = et.root.querySelector('[data-action="extend-head"]');
  const extTailItem = et.root.querySelector('[data-action="extend-tail"]');
  assert.ok(extHeadItem && !extHeadItem.disabled, 'Context menu should offer Extend Head');
  assert.ok(extTailItem && !extTailItem.disabled, 'Context menu should offer Extend Tail');
  extTailItem.click();
  assert.ok(et.root.querySelector('[data-popover="generative-extend"]'), 'Clicking Extend Tail should open Extend popover');

  // End-cap popover should also offer Extend last clip alongside adding a new clip
  et._closeSubPopover();
  const endCapAnchor = document.createElement('button');
  et.root.append(endCapAnchor);
  et._openEndCapPopover(endCapAnchor);
  const extLastBtn = et.root.querySelector('[data-action="extend-last-clip"]');
  assert.ok(extLastBtn, 'End-cap popover should offer Extend last clip for rendered final clip');
  assert.ok(et.root.querySelector('[data-add-join="continue"]'), 'End-cap popover should keep + Continue action');
});

test('openBatchRenderDialog renders generative extend badges from box_meta[id].generative_extend', async () => {
  const body = setupFullDom();
  const plan = {
    ok: true,
    fps: 24,
    order: ['c1', 'c2'],
    box_meta: {
      c1: {
        id: 'c1',
        number: 1,
        frames: 124,
        status: 'outdated',
        reason: 'Generative tail extend (+34f)',
        generative_extend: {
          direction: 'tail',
          mode: 'tail_continuation',
          generated_new_frames: 34,
          anchor_context_frames: 39,
          has_prior_latent: true,
          fallback_full_render: false,
        },
      },
      c2: {
        id: 'c2',
        number: 2,
        frames: 107,
        status: 'outdated',
        reason: 'Generative head extend (+17f; full render fallback)',
        generative_extend: {
          direction: 'head',
          mode: 'head_precursor',
          generated_new_frames: 17,
          anchor_context_frames: 39,
          has_prior_latent: false,
          fallback_full_render: true,
        },
      },
    },
    outdated_items: [
      { key: 'box:c1', kind: 'box', id: 'c1', number: 1, label: 'Clip 1', reason: 'Generative tail extend (+34f)' },
      { key: 'box:c2', kind: 'box', id: 'c2', number: 2, label: 'Clip 2', reason: 'Generative head extend (+17f; full render fallback)' },
    ],
    rendered_items: [],
    bridges_meta: [],
    layers_meta: [],
    unrendered_count: 0,
  };

  const promise = openBatchRenderDialog({ plan, mode: 'outdated', mount: body });
  const badge1 = body.querySelector('[data-extend-badge="c1"]');
  const badge2 = body.querySelector('[data-extend-badge="c2"]');
  assert.ok(badge1, 'Batch render dialog should show generative extend badge for c1');
  assert.equal(badge1.textContent, 'Extend Tail +34f');
  assert.ok(badge2, 'Batch render dialog should show generative extend badge for c2');
  assert.equal(badge2.textContent, 'Extend Head +17f · full render');

  const cancelBtn = findAll(body, (n) => n.tagName === 'BUTTON' && n.textContent === 'Cancel')[0];
  cancelBtn.click();
  const result = await promise;
  assert.equal(result.action, 'cancel');
});

test('Shared openExtendDialog works from Clip Inspector, Classic Timeline, Storyboard, and Command Palette with plain-language copy', async (t) => {
  const doc = {
    version: 1,
    boxes: [
      { id: 'c1', frames: 90, prompt: 'Opening shot' },
      { id: 'c2', frames: 51, prompt: 'Continuing shot' },
      { id: 'c3', frames: 51, cut: true, prompt: 'Unrendered cut shot' },
    ],
  };
  const { editor, et, host, readDoc } = makeStudioFixture(doc, {
    statusById: {
      c1: 'done',
      c2: 'done',
      c3: 'pending',
    },
    hostOverrides: {
      history: {
        endGroup() {},
        record() {},
        canUndo: () => false,
        canRedo: () => false,
      },
      story: () => null,
      hasTextGenerator: () => false,
      hasStillImageInput: () => false,
      showStatusToast: () => {},
      watch: () => ({ running: false }),
      runningBox: () => null,
      title: () => 'Test',
    },
  });
  host.editor = editor;
  const studio = new Studio();
  et.setActive(false);
  studio.open(host);
  t.after(() => studio.close());
  document.body.append(editor.root);

  // 1. Plain-language tooltip check (zero "reverse-anchored" jargon) and Clip Inspector card placement
  editor.select(0);
  assert.equal(editor.extendCard.hidden, false, 'Clip Inspector should show Generative Extend card for rendered clip');
  assert.equal(editor.extendCard.parentNode, editor.coreStrip, 'Clip Inspector extendCard must sit directly on coreStrip');
  assert.equal(editor.extendCard.closest('.h3sw-section:not(.on)'), null, 'Clip Inspector extendCard must not be hidden inside a collapsed SwitchSection');
  assert.equal(editor.extendHeadBtn.disabled, false);
  assert.equal(editor.extendHeadBtn.title, EXTEND_HEAD_TOOLTIP);
  assert.doesNotMatch(editor.extendHeadBtn.title, /reverse-anchored/i);

  et.openClipComposer(0, null, et.root);
  const etHeadBtn = et._composerEl.querySelector('[data-extend-head="c1"]');
  assert.equal(etHeadBtn.title, EXTEND_HEAD_TOOLTIP);
  assert.doesNotMatch(etHeadBtn.title, /reverse-anchored/i);

  // 2. Opening shared dialog from Clip Inspector +Tail, confirming Extend, and verifying focus restoration on Escape
  editor.extendHeadBtn.focus();
  editor.extendHeadBtn.click();
  const dlg = document.body.querySelector('dialog[data-extend-dialog="1"]');
  assert.ok(dlg && dlg.open, 'Clicking Clip Inspector +Head should open shared Generative Extend dialog');
  assert.ok(dlg.querySelector('[data-extend-dir="head"]').classList.contains('is-active'));
  assert.doesNotMatch(dlg.querySelector('[data-extend-note="c1"]').textContent, /reverse-anchored/i);

  // Escape closes dialog and restores focus to trigger button
  dlg.dispatchEvent({ type: 'keydown', key: 'Escape', target: dlg, preventDefault() {}, stopPropagation() {} });
  assert.ok(document.body.querySelector('dialog[data-extend-dialog="1"]') === null, 'Escape should dismiss shared dialog');
  assert.ok(document.activeElement === editor.extendHeadBtn, 'Closing dialog should restore focus to anchor button');

  // 3. Classic Timeline context menu offers Extend Head… / Extend Tail… and executes tail extension on c2
  editor.select(1);
  assert.equal(editor.extendHeadBtn.disabled, true, 'Continuing clip c2 without trim_in should disable +Head in Inspector');
  assert.equal(editor.extendTailBtn.disabled, false, 'Continuing clip c2 should enable +Tail in Inspector');

  const classicClip2 = editor.trackEl.querySelector('[data-box-id="c2"]');
  assert.ok(classicClip2, 'Classic Timeline should render clip bar for c2');
  classicClip2.dispatchEvent({ type: 'contextmenu', clientX: 120, clientY: 80, preventDefault() {}, stopPropagation() {} });
  const ctxMenu = editor.root.querySelector('[data-clip-ctx-menu="1"]');
  assert.ok(ctxMenu, 'Right-clicking Classic Timeline clip bar should open clip context menu');
  const ctxHead = ctxMenu.querySelector('[data-action="extend-head"]');
  const ctxTail = ctxMenu.querySelector('[data-action="extend-tail"]');
  assert.ok(ctxHead && ctxHead.disabled, 'Classic Timeline context menu should disable Extend Head on continuing clip without trim_in');
  assert.ok(ctxTail && !ctxTail.disabled, 'Classic Timeline context menu should enable Extend Tail on rendered clip c2');

  ctxTail.click();
  const dlg2 = document.body.querySelector('dialog[data-extend-dialog="1"]');
  assert.ok(dlg2 && dlg2.open, 'Clicking Extend Tail… in Classic Timeline context menu should open shared dialog');
  dlg2.querySelector('[data-extend-preset="34"]').click();
  dlg2.querySelector('[data-extend-confirm="c2"]').click();
  await new Promise((r) => setTimeout(r, 15));

  const updated = readDoc();
  assert.equal(updated.boxes[1].frames, 85); // 51 + 34
  assert.equal(updated.boxes[1].generative_extend.direction, 'tail');
  assert.equal(updated.boxes[1].generative_extend.generated_new_frames, 34);

  // Mark c2 outdated so pending badge appears across ALL surfaces
  editor.setStatus({
    ok: true,
    boxes: updated.boxes.map((b, i) => ({
      id: b.id,
      index: i,
      status: i === 0 ? 'done' : i === 1 ? 'outdated' : 'pending',
      frames: b.frames,
      file: i < 2 ? { filename: `${b.id}.mp4`, type: 'output' } : null,
    })),
  });

  // 4. Pending badge appears and is clickable in Classic Timeline & Clip Inspector
  const classicBadge = editor.trackEl.querySelector('button[data-extend-badge="c2"]');
  assert.ok(classicBadge, 'Classic Timeline clip bar should render clickable pending Extend Tail +34f badge');
  assert.equal(classicBadge.textContent, 'Extend Tail +34f');
  assert.equal(editor.extendStatusBtn.hidden, false, 'Clip Inspector should show pending Extend badge');
  assert.equal(editor.extendStatusBtn.textContent, 'Extend Tail +34f');
  classicBadge.click();
  const dlgFromBadge = document.body.querySelector('dialog[data-extend-dialog="1"]');
  assert.ok(dlgFromBadge && dlgFromBadge.open, 'Clicking Classic Timeline pending badge should reopen shared dialog');
  dlgFromBadge.dispatchEvent({ type: 'keydown', key: 'Escape', target: dlgFromBadge, preventDefault() {}, stopPropagation() {} });

  // 5. Storyboard card shows Extend button, single-row header pending badge, and disables Extend on unrendered c3
  studio.setStoryboardActive(true, { moveFocus: false });
  studio.storyboardView.render();
  const sbRoot = studio.storyboardView.root;
  const sbBadge2 = sbRoot.querySelector('button[data-extend-badge="c2"]');
  assert.ok(sbBadge2, 'Storyboard card header should render clickable Extend Tail +34f badge');
  assert.equal(sbBadge2.textContent, 'Extend Tail +34f');
  const sbExtend2 = sbRoot.querySelector('button[data-extend-clip="c2"]');
  assert.ok(sbExtend2 && !sbExtend2.disabled, 'Storyboard card should enable Extend button for rendered clip c2');
  const sbExtend3 = sbRoot.querySelector('button[data-extend-clip="c3"]');
  assert.ok(sbExtend3 && sbExtend3.disabled, 'Storyboard card should disable Extend button for unrendered clip c3');

  // Clicking Storyboard pending badge opens shared dialog without leaving Storyboard
  sbBadge2.click();
  const dlgFromSb = document.body.querySelector('dialog[data-extend-dialog="1"]');
  assert.ok(dlgFromSb && dlgFromSb.open, 'Clicking Storyboard pending badge should open shared dialog');
  assert.equal(studio.isStoryboardActive(), true, 'Opening dialog from Storyboard must keep Storyboard active');
  dlgFromSb.dispatchEvent({ type: 'keydown', key: 'Escape', target: dlgFromSb, preventDefault() {}, stopPropagation() {} });

  // 6. Command Palette registers Extend Clip Head... / Extend Clip Tail... under Editing & Patches
  studio.openShortcutsDialog();
  const cmds = studio.shortcutsModal.commands();
  const headCmd = cmds.find((c) => c.id === 'extend-clip-head');
  const tailCmd = cmds.find((c) => c.id === 'extend-clip-tail');
  assert.ok(headCmd && headCmd.category === 'Editing & Patches', 'Extend Clip Head... should be registered under Editing & Patches');
  assert.ok(tailCmd && tailCmd.category === 'Editing & Patches', 'Extend Clip Tail... should be registered under Editing & Patches');

  // On c1 (fresh rendered): both enabled; running headCmd keeps Storyboard active and opens shared dialog
  editor.select(0);
  assert.equal(headCmd.isEnabled(), true);
  assert.equal(tailCmd.isEnabled(), true);
  studio.closeShortcutsDialog({ restoreFocus: false });
  headCmd.run(studio);
  const dlgFromCmd = document.body.querySelector('dialog[data-extend-dialog="1"]');
  assert.ok(dlgFromCmd && dlgFromCmd.open, 'Command Palette Extend Clip Head... should open shared dialog');
  assert.ok(dlgFromCmd.querySelector('[data-extend-dir="head"]').classList.contains('is-active'));
  assert.equal(studio.isStoryboardActive(), true, 'Running Command Palette extend command should not switch away from active Storyboard view');
  dlgFromCmd.dispatchEvent({ type: 'keydown', key: 'Escape', target: dlgFromCmd, preventDefault() {}, stopPropagation() {} });

  // On unrendered c3: both commands disabled, Clip Inspector extend card hidden
  editor.select(2);
  assert.equal(editor.extendCard.hidden, true, 'Clip Inspector should hide Generative Extend card for unrendered clip');
  assert.equal(headCmd.isEnabled(), false, 'Extend Clip Head... must be disabled for unrendered clip');
  assert.equal(tailCmd.isEnabled(), false, 'Extend Clip Tail... must be disabled for unrendered clip');

  // Read-only timeline disables commands and renders pending badge as non-interactive span
  editor.select(0);
  editor.state.requires = ['future-feature-1'];
  editor.render();
  studio.storyboardView.render();
  assert.equal(headCmd.isEnabled(), false, 'Extend Clip Head... must be disabled on read-only timeline');
  assert.equal(tailCmd.isEnabled(), false, 'Extend Clip Tail... must be disabled on read-only timeline');
  assert.equal(editor.openExtendDialog(0, { direction: 'tail' }), null, 'openExtendDialog must refuse read-only timeline');
  assert.ok(sbRoot.querySelector('button[data-extend-badge="c2"]') === null);
  assert.ok(sbRoot.querySelector('span[data-extend-badge="c2"]'), 'Read-only Storyboard should render pending badge as non-interactive span');
  assert.equal(formatPendingExtendBadge(updated.boxes[1], 'done'), null, 'Pending badge must disappear once clip status is done');
});

test('Pending extend badge queues render directly without double-extending and closes modal before batch dialog', async (t) => {
  const doc = {
    version: 1,
    boxes: [
      { id: 'c1', frames: 90, prompt: 'Opening shot' },
      { id: 'c2', frames: 51, prompt: 'Continuing shot' },
    ],
  };
  const { editor, et, host, readDoc } = makeStudioFixture(doc, {
    statusById: { c1: 'done', c2: 'done' },
  });
  host.editor = editor;
  et.setActive(false);
  document.body.append(editor.root);

  // Stage a +34f tail extend on c2
  await editor.extendClip('c2', { direction: 'tail', deltaFrames: 34, andRender: false });
  assert.equal(readDoc().boxes[1].frames, 85);
  assert.equal(readDoc().boxes[1].generative_extend.generated_new_frames, 34);
  assert.equal(readDoc().boxes[1].generative_extend.previous_rendered_frames, 51);

  // Mark c2 outdated so pending badge appears; also ensure Clip Inspector card stays outside collapsed SwitchSection
  editor.setStatus({
    ok: true,
    boxes: readDoc().boxes.map((b, i) => ({
      id: b.id,
      index: i,
      status: i === 1 ? 'outdated' : 'done',
      frames: b.frames,
      file: { filename: `${b.id}.mp4`, type: 'output' },
    })),
  });
  editor.select(1);
  assert.equal(editor.extendCard.hidden, false);
  assert.equal(editor.extendCard.closest('.h3sw-section:not(.on)'), null);

  let extendClipCalls = 0;
  const origExtendClip = editor.extendClip.bind(editor);
  editor.extendClip = async (...args) => {
    extendClipCalls += 1;
    return origExtendClip(...args);
  };

  let extendDialogOpenDuringQueue = null;
  let queueCalls = 0;
  editor.queueSelected = async () => {
    queueCalls += 1;
    extendDialogOpenDuringQueue = Boolean(document.body.querySelector('dialog[data-extend-dialog="1"]'));
  };

  // Click pending badge in Classic Timeline and submit Render pending (+34f)
  const classicBadge = editor.trackEl.querySelector('button[data-extend-badge="c2"]');
  assert.ok(classicBadge, 'Pending badge should be clickable');
  classicBadge.click();

  const dlg = document.body.querySelector('dialog[data-extend-dialog="1"]');
  assert.ok(dlg && dlg.open, 'Clicking pending badge should open dialog');
  const extendBtn = dlg.querySelector('[data-extend-confirm="c2"]');
  const renderBtn = dlg.querySelector('[data-extend-and-render="c2"]');
  assert.equal(extendBtn.hidden, true, 'Extend button must be hidden when a pending extend is already staged');
  assert.equal(renderBtn.hidden, false);
  assert.equal(renderBtn.disabled, false);
  assert.equal(renderBtn.textContent, 'Render pending (+34f)');
  assert.equal(dlg.querySelector('[data-extend-frames="c2"]').disabled, true);

  renderBtn.click();
  await new Promise((r) => setTimeout(r, 15));

  assert.equal(extendClipCalls, 0, 'Submitting Render pending must NOT re-call extendClip or double-extend');
  assert.equal(queueCalls, 1, 'Submitting Render pending must queue render directly');
  assert.equal(extendDialogOpenDuringQueue, false, 'Extend modal must close before queueSelected opens');
  assert.equal(readDoc().boxes[1].frames, 85, 'Clip length must stay 85f without double-extending');
  assert.equal(readDoc().boxes[1].generative_extend.generated_new_frames, 34);
  assert.equal(readDoc().boxes[1].generative_extend.previous_rendered_frames, 51);
});

test('Locked tracks guard all Generative Extend entry points and extendClip throws trackLockedMessage', async (t) => {
  const doc = {
    version: 1,
    tracks: [
      { id: 'v1', name: 'Video 1', locked: true },
    ],
    boxes: [
      {
        id: 'c1',
        track: 'v1',
        start: 0,
        frames: 124,
        prompt: 'Locked track shot',
        generative_extend: {
          direction: 'tail',
          mode: 'tail_continuation',
          generated_new_frames: 34,
          previous_rendered_frames: 90,
        },
      },
    ],
  };
  const { editor, et, host } = makeStudioFixture(doc, {
    statusById: { c1: 'outdated' },
    hostOverrides: {
      history: {
        endGroup() {},
        record() {},
        canUndo: () => false,
        canRedo: () => false,
      },
      story: () => null,
      hasTextGenerator: () => false,
      hasStillImageInput: () => false,
      showStatusToast: () => {},
      watch: () => ({ running: false }),
      runningBox: () => null,
      title: () => 'Test',
    },
  });
  host.editor = editor;
  const studio = new Studio();
  et.setActive(false);
  studio.open(host);
  t.after(() => studio.close());
  document.body.append(editor.root);

  editor.select(0);
  // 1. extendClip throws trackLockedMessage and openExtendDialog refuses
  await assert.rejects(
    () => editor.extendClip(0, { direction: 'tail', deltaFrames: 17 }),
    /locked/i,
    'extendClip must throw trackLockedMessage on locked track',
  );
  assert.equal(editor.openExtendDialog(0, { direction: 'tail' }), null, 'openExtendDialog must refuse locked track');
  assert.equal(openExtendDialog({ editor, idx: 0, direction: 'tail' }), null, 'shared openExtendDialog must refuse locked track');

  // 2. Clip Inspector disables +Head, +Tail, and pending badge with locked tooltip
  assert.equal(editor.extendHeadBtn.disabled, true);
  assert.equal(editor.extendTailBtn.disabled, true);
  assert.equal(editor.extendStatusBtn.disabled, true);
  assert.match(editor.extendTailBtn.title, /locked/i);

  // 3. TrackEditor clip context menu disables Extend Head / Tail and renders non-interactive badge
  editor.trackEditor._openClipContextMenu(0, editor.trackEl, { clientX: 50, clientY: 50 });
  const ctxMenu = editor.root.querySelector('[data-clip-ctx-menu="1"]');
  assert.ok(ctxMenu);
  assert.equal(ctxMenu.querySelector('[data-action="extend-head"]').disabled, true);
  assert.equal(ctxMenu.querySelector('[data-action="extend-tail"]').disabled, true);
  assert.match(ctxMenu.querySelector('[data-action="extend-tail"]').title, /locked/i);
  editor.trackEditor._closeClipContextMenu();

  // 4. Storyboard disables Extend button and renders pending badge as non-interactive span
  studio.setStoryboardActive(true, { moveFocus: false });
  studio.storyboardView.render();
  const sbBtn = studio.storyboardView.root.querySelector('button[data-extend-clip="c1"]');
  assert.ok(sbBtn && sbBtn.disabled);
  assert.match(sbBtn.title, /locked/i);
  assert.equal(studio.storyboardView.root.querySelector('button[data-extend-badge="c1"]'), null);
  assert.ok(studio.storyboardView.root.querySelector('span[data-extend-badge="c1"]'));

  // 5. Command Palette disables both extend commands
  studio.openShortcutsDialog();
  const cmds = studio.shortcutsModal.commands();
  assert.equal(cmds.find((c) => c.id === 'extend-clip-head').isEnabled(), false);
  assert.equal(cmds.find((c) => c.id === 'extend-clip-tail').isEnabled(), false);
  studio.closeShortcutsDialog({ restoreFocus: false });

  // 6. Expanded Timeline disables chips, context menu, and popover opener on locked track
  et.setActive(true);
  et.render();
  et.openClipComposer(0, null, et.root);
  const etTail = et._composerEl.querySelector('[data-extend-tail="c1"]');
  assert.ok(etTail && etTail.disabled);
  assert.match(etTail.title, /locked/i);
  et._openExtendPopover(0, 'tail', et.root);
  assert.equal(et.root.querySelector('[data-popover="generative-extend"]'), null);
});

test('Extend modal closes on Studio teardown, validates empty input, blocks busy dismissal, and avoids dialog stacking', async (t) => {
  const doc = {
    version: 1,
    boxes: [
      { id: 'c1', frames: 90, prompt: 'Opening shot' },
    ],
  };
  const { editor, et, host } = makeStudioFixture(doc, {
    statusById: { c1: 'done' },
    hostOverrides: {
      history: {
        endGroup() {},
        record() {},
        canUndo: () => false,
        canRedo: () => false,
      },
      story: () => null,
      hasTextGenerator: () => false,
      hasStillImageInput: () => false,
      showStatusToast: () => {},
      watch: () => ({ running: false }),
      runningBox: () => null,
      title: () => 'Test',
    },
  });
  host.editor = editor;
  const studio = new Studio();
  et.setActive(false);
  studio.open(host);
  t.after(() => studio.close());
  document.body.append(editor.root);

  // 1. promptDraftsReady() === false blocks openExtendDialog
  editor.promptDraftsReady = () => false;
  assert.equal(editor.openExtendDialog(0, { direction: 'tail' }), null);
  editor.promptDraftsReady = () => true;

  // 2. Open modal closes on Studio.onProjectSwitched() and Studio.close()
  assert.ok(editor.openExtendDialog(0, { direction: 'tail' }));
  assert.ok(document.body.querySelector('dialog[data-extend-dialog="1"]'));
  studio.onProjectSwitched();
  assert.equal(document.body.querySelector('dialog[data-extend-dialog="1"]'), null, 'onProjectSwitched must close open Extend modal');

  // 3. Empty/invalid framesInput sets deltaFrames = null and disables submit buttons
  assert.ok(editor.openExtendDialog(0, { direction: 'tail' }));
  const dlg = document.body.querySelector('dialog[data-extend-dialog="1"]');
  const framesInput = dlg.querySelector('[data-extend-frames="c1"]');
  const extendBtn = dlg.querySelector('[data-extend-confirm="c1"]');
  const extendRenderBtn = dlg.querySelector('[data-extend-and-render="c1"]');
  framesInput.value = '';
  framesInput.dispatchEvent({ type: 'input' });
  assert.equal(framesInput.value, '', 'Empty input must not be overwritten');
  assert.equal(extendBtn.disabled, true, 'Empty input must disable Extend button');
  assert.equal(extendRenderBtn.disabled, true, 'Empty input must disable Extend & Render button');

  framesInput.value = '17';
  framesInput.dispatchEvent({ type: 'input' });
  assert.equal(extendBtn.disabled, false);

  // 4. Busy-state disables cancel/close and blocks Escape; falsy extendClip result keeps dialog open with error
  let resolveInFlight = null;
  const origExtendClip = editor.extendClip.bind(editor);
  editor.extendClip = () => new Promise((resolve) => { resolveInFlight = resolve; });
  extendBtn.click();
  const cancelBtn = findAll(dlg, (n) => n.tagName === 'BUTTON' && n.textContent === 'Cancel')[0];
  const closeBtn = dlg.querySelector('.h3c-dialog-close');
  assert.equal(cancelBtn.disabled, true, 'Cancel button must be disabled while busy');
  assert.equal(closeBtn.disabled, true, 'Close button must be disabled while busy');
  dlg.dispatchEvent({ type: 'keydown', key: 'Escape', target: dlg, preventDefault() {}, stopPropagation() {} });
  assert.ok(document.body.querySelector('dialog[data-extend-dialog="1"]'), 'Escape must not dismiss dialog while busy');

  resolveInFlight(null);
  await new Promise((r) => setTimeout(r, 15));
  assert.ok(document.body.querySelector('dialog[data-extend-dialog="1"]'), 'Falsy extendClip result must keep dialog open');
  assert.equal(dlg.querySelector('[data-extend-error="c1"]').hidden, false, 'Error alert must appear on falsy result');
  assert.equal(cancelBtn.disabled, false);
  assert.equal(closeBtn.disabled, false);

  // 5. Standalone Extend & Render closes modal before invoking queueSelected()
  editor.extendClip = origExtendClip;
  let extendDialogOpenAtQueue = null;
  editor.queueSelected = async () => {
    extendDialogOpenAtQueue = Boolean(document.body.querySelector('dialog[data-extend-dialog="1"]'));
  };
  extendRenderBtn.click();
  await new Promise((r) => setTimeout(r, 15));
  assert.equal(extendDialogOpenAtQueue, false, 'Standalone Extend & Render must close Extend dialog before calling queueSelected()');

  // 6. Studio.close() also closes an open Extend dialog
  assert.ok(editor.openExtendDialog(0, { direction: 'tail' }));
  assert.ok(document.body.querySelector('dialog[data-extend-dialog="1"]'));
  studio.close();
  assert.equal(document.body.querySelector('dialog[data-extend-dialog="1"]'), null, 'Studio.close() must close open Extend modal');
});

test('Post-close renderProjectClip rejections surface errors via showToast and setStatus', async () => {
  const doc = {
    version: 1,
    boxes: [
      { id: 'c1', frames: 90, prompt: 'Opening shot' },
      {
        id: 'c2',
        frames: 85,
        prompt: 'Pending extend shot',
        generative_extend: {
          direction: 'tail',
          mode: 'tail_continuation',
          generated_new_frames: 34,
          previous_rendered_frames: 51,
        },
      },
    ],
  };
  const toasts = [];
  const renderCalls = [];
  let renderError = new Error('HTTP 409: render already queued');
  const { editor, et, host } = makeStudioFixture(doc, {
    statusById: { c1: 'done', c2: 'outdated' },
    hostOverrides: {
      isManaged: () => true,
      showToast: (msg) => toasts.push(msg),
      extendClip: async (clipId, payload) => ({
        ok: true,
        extend_plan: { needs_generation: true, direction: payload.direction, added_frames: payload.delta_frames },
      }),
      renderProjectClip: async (clipId) => {
        renderCalls.push({
          clipId,
          dialogStillOpen: Boolean(document.body.querySelector('dialog[data-extend-dialog="1"]')),
        });
        throw renderError;
      },
    },
  });
  host.editor = editor;
  et.setActive(false);
  document.body.append(editor.root);

  // Verify pending badge tooltip copy uses "review or render"
  const badge = formatPendingExtendBadge(editor.state.boxes[1], 'outdated');
  assert.ok(badge);
  assert.match(badge.title(), /review or render/i);
  assert.match(badge.ariaLabel(2), /review or render/i);

  // 1. runRenderPending: rejected renderProjectClip after dialog closes surfaces error via toast & status
  assert.ok(editor.openExtendDialog(1, { direction: 'tail' }));
  const pendingDlg = document.body.querySelector('dialog[data-extend-dialog="1"]');
  assert.ok(pendingDlg && pendingDlg.open);
  pendingDlg.querySelector('[data-extend-and-render="c2"]').click();
  await new Promise((r) => setTimeout(r, 15));

  assert.equal(renderCalls.length, 1);
  assert.equal(renderCalls[0].clipId, 'c2');
  assert.equal(renderCalls[0].dialogStillOpen, false, 'Dialog must close before renderProjectClip runs');
  assert.equal(toasts.at(-1), 'HTTP 409: render already queued');
  assert.equal(editor.status?.unavailable, 'HTTP 409: render already queued');

  // 2. runExtend({ andRender: true }): rejected renderProjectClip after dialog closes surfaces error via toast & status
  renderError = new Error('Network error while starting clip render');
  assert.ok(editor.openExtendDialog(0, { direction: 'tail' }));
  const extendDlg = document.body.querySelector('dialog[data-extend-dialog="1"]');
  assert.ok(extendDlg && extendDlg.open);
  extendDlg.querySelector('[data-extend-and-render="c1"]').click();
  await new Promise((r) => setTimeout(r, 15));

  assert.equal(renderCalls.length, 2);
  assert.equal(renderCalls[1].clipId, 'c1');
  assert.equal(renderCalls[1].dialogStillOpen, false, 'Dialog must close before renderProjectClip runs');
  assert.equal(toasts.at(-1), 'Network error while starting clip render');
  assert.equal(editor.status?.unavailable, 'Network error while starting clip render');
});

test('canGenerativeExtend accepts and forwards trackIndex to avoid unindexed track scans', async () => {
  const tracks = await import('../../web/h3c_tracks.mjs');
  const model = await import('../../web/h3c_timeline_model.mjs');
  const state = {
    version: 1,
    tracks: [
      { id: 'v1', name: 'V1', type: 'video', order: 0 },
      { id: 'v2', name: 'V2', type: 'video', order: 1 },
    ],
    boxes: [
      { id: 'c1', track: 'v1', start: 0, frames: 56, cut: true, prompt: 'Opening on V1' },
      { id: 'c2', track: 'v2', start: 0, frames: 56, cut: true, prompt: 'Opening on V2' },
      { id: 'c3', track: 'v1', start: 56, frames: 51, cut: false, prompt: 'Continuing on V1' },
    ],
  };
  const trackIndex = tracks.buildIndex(state, (_box, idx, ti) => model.visibleFrames(state, idx, ti));

  let indexReads = 0;
  const wrapArray = (arr) => new Proxy(arr, {
    get(target, prop, receiver) {
      if (typeof prop === 'string' && /^\d+$/.test(prop)) indexReads += 1;
      return Reflect.get(target, prop, receiver);
    },
  });
  const instrumentedIndex = {
    ...trackIndex,
    prevIndex: wrapArray(trackIndex.prevIndex),
    prevAnyIndex: wrapArray(trackIndex.prevAnyIndex),
  };

  const unindexedHead = canGenerativeExtend(state, 2, 'head', { contextFrames: 39 });
  const indexedHead = canGenerativeExtend(state, 2, 'head', { contextFrames: 39, trackIndex: instrumentedIndex });
  const unindexedTail = canGenerativeExtend(state, 2, 'tail', { contextFrames: 39 });
  const indexedTail = canGenerativeExtend(state, 2, 'tail', { contextFrames: 39, trackIndex: instrumentedIndex });

  assert.deepEqual(indexedHead, unindexedHead, 'Indexed head extend eligibility must match unindexed result');
  assert.deepEqual(indexedTail, unindexedTail, 'Indexed tail extend eligibility must match unindexed result');
  assert.equal(indexedHead.fresh, false, 'Continuing clip on V1 must remain non-fresh');
  assert.ok(indexReads >= 4, `Expected trackIndex lookup arrays to be consulted by isFresh and renderedFrames (got ${indexReads} reads)`);
});

test('applyExtendClipToTimeline coalesces pending extends, rejects conflicts without mutating, and honors renderedExtendDone', () => {
  const makeTl = () => ({
    version: 1,
    markers: [{ id: 'm1', frame: 15, label: 'Beat' }, { id: 'm2', frame: 50, label: 'Cue' }],
    boxes: [
      { id: 'b1', frames: 39, cut: true, prompt: 'Opening' },
      { id: 'b2', frames: 68, cut: false, prompt: 'Next' },
    ],
  });

  // 1. Tail + tail coalesces anchored to original previous_rendered_frames
  const tl = makeTl();
  const first = applyExtendClipToTimeline(tl, {
    boxId: 'b1',
    direction: 'tail',
    deltaFrames: 17,
    extendPrompt: 'slow push',
    seed: 7,
  });
  assert.equal(tl.boxes[0].frames, 56);
  assert.equal(first.spec.previous_rendered_frames, 39);
  assert.equal(first.spec.generated_new_frames, 17);

  // Opposite direction rejected without mutating state
  const snapshot = JSON.stringify(tl);
  assert.throws(
    () => applyExtendClipToTimeline(tl, { boxId: 'b1', direction: 'head', deltaFrames: 17 }),
    /pending "tail" generative_extend is unrendered/i,
  );
  assert.equal(JSON.stringify(tl), snapshot);

  // Conflicting prompt and seed rejected without mutating state
  assert.throws(
    () => applyExtendClipToTimeline(tl, { boxId: 'b1', direction: 'tail', deltaFrames: 17, extendPrompt: 'different' }),
    /Conflicting extend_prompt/i,
  );
  assert.throws(
    () => applyExtendClipToTimeline(tl, { boxId: 'b1', direction: 'tail', deltaFrames: 17, seed: 99 }),
    /Conflicting seed/i,
  );
  assert.equal(JSON.stringify(tl), snapshot);

  // Same-direction tail extend coalesces
  const second = applyExtendClipToTimeline(tl, { boxId: 'b1', direction: 'tail', deltaFrames: 17 });
  assert.equal(tl.boxes[0].frames, 73);
  assert.equal(second.spec.previous_rendered_frames, 39);
  assert.equal(second.spec.generated_new_frames, 34);
  assert.equal(second.spec.requested_delta_frames, 34);
  assert.equal(second.spec.effective_added_frames, 34);
  assert.equal(second.spec.prompt, 'slow push');
  assert.equal(second.spec.seed, 7);
  assert.deepEqual(tl.markers.map((m) => m.frame), [15, 84]);

  // Passing matching renderedExtendDone unblocks opposite direction
  const doneFp = specFingerprint(tl.boxes[0].generative_extend);
  assert.ok(doneFp && /^[0-9a-f]{16}$/.test(doneFp));
  const afterRender = applyExtendClipToTimeline(tl, {
    boxId: 'b1',
    direction: 'head',
    deltaFrames: 17,
    renderedExtendDone: doneFp,
  });
  assert.equal(afterRender.spec.direction, 'head');
  assert.equal(afterRender.spec.previous_rendered_frames, 73);
  assert.equal(afterRender.spec.generated_new_frames, 17);
  assert.equal(afterRender.spec.head_frame_shift, 17);
  assert.equal(tl.boxes[0].frames, 90);
});

test('applyExtendClipToTimeline shifts all nested head coordinates and applies speed-retimed ripple & overlap checks', () => {
  // 1. Nested head coordinates parity with h3_continuity/clip_edits.py
  const nestedTl = {
    version: 1,
    tracks: [{ id: 'v1', name: 'V1' }],
    bible: {
      entities: [
        {
          id: 'hero',
          pins: [
            { box: 'b1', frame: 9 },
            { box: 'b2', frame: 4 },
          ],
        },
      ],
    },
    boxes: [
      {
        id: 'b1',
        track: 'v1',
        start: 0,
        frames: 39,
        cut: true,
        prompt: 'Shot 1',
        patches: [
          {
            id: 'p1',
            in_frame: 10,
            out_frame: 27,
            snapped_start: 5,
            snapped_end: 22,
            guide_frame: 12,
            keyframe_guides: [{ frame: 11, image: 'a.png' }, { frame: 19, image: 'b.png' }],
            spatial_mask: { keyframes: [{ frame: 13, x: 0.1 }, { frame: 21, x: 0.5 }] },
            visual_boxes: [{ id: 'vb1', keyframes: [{ frame: 14, w: 0.2 }, { frame: 24, w: 0.4 }] }],
          },
        ],
        switch: { cuts: [{ at: 18, to: 'cam2' }] },
        plate_changes: [{ frame: 20, plate: 'p.png' }],
        previews: [
          { frame: 0, target: { kind: 'first' } },
          { frame: 25, target: { kind: 'shot', shot: 2 } },
        ],
        layers: [
          {
            id: 'l1',
            previews: [
              { shot: 1, frame: 0 },
              { frame: 16, target: { kind: 'shot', shot: 2 } },
            ],
          },
        ],
      },
      {
        id: 'b2',
        track: 'v1',
        start: 39,
        frames: 39,
        cut: true,
        prompt: 'Shot 2',
        memories: [{ box: 'b1', frame: 7 }, { box: 'other', frame: 5 }],
        layers: [{ id: 'l2', memories: [{ box: 'b1', frame: 15 }] }],
      },
    ],
  };

  applyExtendClipToTimeline(nestedTl, { boxId: 'b1', direction: 'head', deltaFrames: 17 });
  applyExtendClipToTimeline(nestedTl, { boxId: 'b1', direction: 'head', deltaFrames: 17 });
  // Total head shift is +34 (17 + 17)
  const b1 = nestedTl.boxes[0];
  assert.equal(b1.generative_extend.head_frame_shift, 34);
  assert.deepEqual(b1.patches[0].keyframe_guides.map((g) => g.frame), [45, 53]);
  assert.deepEqual(b1.patches[0].spatial_mask.keyframes.map((k) => k.frame), [47, 55]);
  assert.deepEqual(b1.patches[0].visual_boxes[0].keyframes.map((k) => k.frame), [48, 58]);
  assert.deepEqual(b1.switch.cuts.map((c) => c.at), [52]);
  assert.deepEqual(b1.layers[0].previews.map((p) => p.frame), [0, 50]);
  assert.equal(nestedTl.boxes[1].memories[0].frame, 41);
  assert.equal(nestedTl.boxes[1].memories[1].frame, 5);
  assert.equal(nestedTl.boxes[1].layers[0].memories[0].frame, 49);
  assert.equal(nestedTl.bible.entities[0].pins[0].frame, 43);
  assert.equal(nestedTl.bible.entities[0].pins[1].frame, 4);

  // 2. Speed-retimed 0.5x clip (39f -> 78 visible, +17f raw -> 56f -> 112 visible, +34 retimed ripple)
  const slowTl = {
    version: 1,
    tracks: [{ id: 'v1', name: 'V1' }],
    markers: [{ id: 'm1', frame: 78, label: 'End' }],
    boxes: [
      { id: 'c1', track: 'v1', start: 0, frames: 39, speed: 0.5, cut: true, prompt: 'Slow' },
      { id: 'c2', track: 'v1', start: 98, frames: 39, cut: true, prompt: 'Next' },
    ],
  };
  // Non-ripple overlap at retimed bound: 78 + 34 = 112 > 98 (raw +17 would falsely think 78+17=95 <= 98!)
  assert.throws(
    () => applyExtendClipToTimeline(slowTl, { boxId: 'c1', direction: 'tail', deltaFrames: 17, ripple: false }),
    /overlaps clip starting at frame 98/i,
  );
  const slowRes = applyExtendClipToTimeline(slowTl, { boxId: 'c1', direction: 'tail', deltaFrames: 17, ripple: true });
  assert.equal(slowRes.plan.visible_frames_before, 78);
  assert.equal(slowRes.plan.visible_frames_after, 112);
  assert.equal(slowTl.boxes[1].start, 132); // 98 + 34
  assert.equal(slowTl.markers[0].frame, 112); // 78 + 34

  // 3. Speed-retimed 2.0x clip (39f -> 20 visible, +17f raw -> 56f -> 28 visible, +8 retimed ripple)
  const fastTl = {
    version: 1,
    tracks: [{ id: 'v1', name: 'V1' }],
    markers: [{ id: 'm1', frame: 20, label: 'End' }],
    boxes: [
      { id: 'c1', track: 'v1', start: 0, frames: 39, speed: 2.0, cut: true, prompt: 'Fast' },
      { id: 'c2', track: 'v1', start: 28, frames: 39, cut: true, prompt: 'Next' },
    ],
  };
  // Non-ripple fits exactly at retimed bound: 20 + 8 = 28 <= 28 (raw +17 would falsely reject!)
  const fastRes = applyExtendClipToTimeline(fastTl, { boxId: 'c1', direction: 'tail', deltaFrames: 17, ripple: false });
  assert.equal(fastRes.plan.visible_frames_before, 20);
  assert.equal(fastRes.plan.visible_frames_after, 28);
  assert.equal(fastTl.boxes[1].start, 28);
});

test('TimelineEditor.extendClip passes generative_extend_done and h3c_extend_dialog previews coalescing, errors, and speed retiming', async () => {
  const doc = {
    version: 1,
    boxes: [
      { id: 'c1', frames: 39, speed: 0.5, cut: true, prompt: 'Slow shot' },
    ],
  };
  const { editor, et, host, readDoc } = makeStudioFixture(doc, {
    statusById: { c1: 'done' },
  });
  host.editor = editor;
  et.setActive(false);
  document.body.append(editor.root);

  // 1. Open dialog on 0.5x retimed clip: preview summary should show retimed visible seconds (56f @ 0.5x = 112f = 4.7s at 24fps)
  assert.ok(editor.openExtendDialog(0, { direction: 'tail' }));
  let dlg = document.body.querySelector('dialog[data-extend-dialog="1"]');
  dlg.querySelector('[data-extend-preset="17"]').click();
  const summary1 = dlg.querySelector('.h3ce-extend-summary').textContent;
  assert.match(summary1, /generate \+17f → 56f \(4\.7s visible\)/);
  dlg.close('cancel');

  // 2. Stage a +17f tail extend, keeping status 'done' WITHOUT generative_extend_done (unrendered pending extend)
  await editor.extendClip('c1', { direction: 'tail', deltaFrames: 17, andRender: false });
  const pendingSpec = readDoc().boxes[0].generative_extend;
  assert.equal(pendingSpec.generated_new_frames, 17);

  // Open dialog on same direction ('tail'): preview should coalesce (+34f -> 73f, 146f = 6.1s visible at 24fps)
  assert.ok(editor.openExtendDialog(0, { direction: 'tail' }));
  dlg = document.body.querySelector('dialog[data-extend-dialog="1"]');
  dlg.querySelector('[data-extend-preset="17"]').click();
  const summaryCoalesced = dlg.querySelector('.h3ce-extend-summary').textContent;
  assert.match(summaryCoalesced, /generate \+34f → 73f \(6\.1s visible\) · coalesced from 39f/);

  // Switch direction to 'head' while pending 'tail' is unrendered -> dialog surfaces error and disables submit
  dlg.querySelector('[data-extend-dir="head"]').click();
  const errEl = dlg.querySelector('.h3ce-extend-error');
  assert.equal(errEl.hidden, false);
  assert.match(errEl.textContent, /pending "tail" generative_extend is unrendered/i);
  assert.equal(dlg.querySelector('[data-extend-confirm="c1"]').disabled, true);
  dlg.close('cancel');

  // 3. Stamp matching generative_extend_done on status -> opposite-direction extend succeeds via TimelineEditor.extendClip
  editor.setStatus({
    ok: true,
    boxes: [{
      id: 'c1',
      index: 0,
      status: 'done',
      frames: 56,
      generative_extend_done: specFingerprint(pendingSpec),
    }],
  });
  const headRes = await editor.extendClip('c1', { direction: 'head', deltaFrames: 17, andRender: false });
  assert.equal(headRes.ok, true);
  assert.equal(readDoc().boxes[0].generative_extend.direction, 'head');
  assert.equal(readDoc().boxes[0].generative_extend.previous_rendered_frames, 56);
});

test('Malformed generative_extend does not lock extend dialog into Render pending (+0f)', () => {
  const doc = {
    version: 1,
    boxes: [
      {
        id: 'c1',
        frames: 39,
        cut: true,
        prompt: 'Shot with malformed spec',
        generative_extend: { direction: 'tail' }, // missing generated_new_frames -> specFingerprint === null
      },
    ],
  };
  const { editor, et, host } = makeStudioFixture(doc, {
    statusById: { c1: 'outdated' },
  });
  host.editor = editor;
  et.setActive(false);
  document.body.append(editor.root);

  assert.ok(editor.openExtendDialog(0, { direction: 'tail' }));
  const dlg = document.body.querySelector('dialog[data-extend-dialog="1"]');
  const extendBtn = dlg.querySelector('[data-extend-confirm="c1"]');
  const renderBtn = dlg.querySelector('[data-extend-and-render="c1"]');
  assert.equal(extendBtn.hidden, false, 'Extend button must stay visible when generative_extend is malformed/inactive');
  assert.notEqual(renderBtn.textContent, 'Render pending (+0f)');
  assert.equal(dlg.querySelector('[data-extend-frames="c1"]').disabled, false);
  dlg.close('cancel');
});

test('applyExtendClipToTimeline supports seconds-only boxes and enforces seed <= MAX_SEED', () => {
  const tl = {
    version: 1,
    boxes: [
      { id: 's1', seconds: 2, cut: true, prompt: 'Seconds-only clip' },
    ],
  };
  assert.throws(
    () => applyExtendClipToTimeline(tl, { boxId: 's1', direction: 'tail', deltaFrames: 17, seed: 2 ** 64 }),
    /seed must be an integer between 0 and 18446744073709551615/,
  );
  const res = applyExtendClipToTimeline(tl, { boxId: 's1', direction: 'tail', deltaFrames: 17, seed: 9007199254740991 });
  assert.equal(res.plan.previous_rendered_frames, 56);
  assert.equal(res.plan.new_box_frames, 73);
  assert.equal(tl.boxes[0].frames, 73);
  assert.equal(tl.boxes[0].seconds, undefined);
});

