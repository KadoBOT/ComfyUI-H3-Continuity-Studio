import test from 'node:test';
import assert from 'node:assert/strict';
import { findAll, installDom } from '../web/fake_dom.mjs';

installDom();
const fakeElProto = Object.getPrototypeOf(document.createElement('div'));
fakeElProto.getBoundingClientRect ??= () => ({ left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100 });
if (!('validity' in fakeElProto)) Object.defineProperty(fakeElProto, 'validity', { get: () => ({ valid: true }) });
fakeElProto.querySelectorAll ??= function (sel) {
  if (sel.startsWith('.')) {
    const cls = sel.slice(1);
    return findAll(this, (n) => n !== this && n.classList?.contains(cls));
  }
  return [];
};
fakeElProto.querySelector ??= function (sel) { return this.querySelectorAll(sel)[0] ?? null; };
fakeElProto.setCustomValidity ??= () => {};
fakeElProto.focus ??= () => {};
fakeElProto.closest ??= function (sel) {
  if (!sel.startsWith('.')) return null;
  const cls = sel.slice(1);
  for (let cur = this; cur; cur = cur.parentNode) if (cur.classList?.contains(cls)) return cur;
  return null;
};

const { TimelineEditor } = await import('../../web/h3c_timeline_editor.mjs');

function makeEditor({ boxes, preflightCalls = [], queuedCalls = [] }) {
  let stored = JSON.stringify({ version: 1, prompt: '', boxes });
  const host = {
    read: () => stored,
    write: (value) => { stored = value; },
    context: () => 39,
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    viewUrl: (file) => `/view?filename=${file?.filename ?? file ?? ''}`,
    changed() {},
    preflight: async (box, count, rebuild) => {
      preflightCalls.push({ box, count, rebuild });
      return { cancelled: false, receipt: rebuild ? { box: boxes[box - 1].id, rebuild: true } : null };
    },
    queue: async (...args) => { queuedCalls.push(args); },
    timelineSize: () => [1024, 576],
  };
  return new TimelineEditor(host);
}

test('boxRebuildButton sits beside boxRenderButton and shows only when a following continuation clip has a take', () => {
  const editor = makeEditor({
    boxes: [
      { id: 'a', frames: 107, prompt: 'First clip', seed: 1, cut: false },
      { id: 'b', frames: 102, prompt: 'Second clip', seed: 2, cut: false },
      { id: 'c', frames: 107, prompt: 'Third clip', seed: 3, cut: true },
    ],
  });
  assert.ok(editor.boxRebuildButton, 'expected editor.boxRebuildButton to exist');
  assert.equal(editor.boxRebuildButton.parentNode, editor.boxRenderButton.parentNode);

  // Without a rendered take on clip 2, rebuild button is hidden on clip 1.
  editor.setStatus({ ok: true, boxes: [{ id: 'a', status: 'done' }, { id: 'b', status: 'pending' }, { id: 'c', status: 'pending' }] });
  editor.select(0);
  assert.equal(editor.boxRebuildButton.hidden, true);

  // Once clip 2 has a rendered take and continues from clip 1, rebuild button is visible on clip 1.
  editor.setStatus({ ok: true, boxes: [{ id: 'a', status: 'done' }, { id: 'b', status: 'done' }, { id: 'c', status: 'done' }] });
  editor.select(0);
  assert.equal(editor.boxRebuildButton.hidden, false);
  assert.equal(editor.boxRebuildButton.disabled, editor.boxRenderButton.disabled);

  // On clip 2, clip 3 is a Cut (fresh), so rebuild button is hidden.
  editor.select(1);
  assert.equal(editor.boxRebuildButton.hidden, true);

  // On clip 3 (last clip), rebuild button is hidden.
  editor.select(2);
  assert.equal(editor.boxRebuildButton.hidden, true);
});

test('clicking boxRebuildButton triggers exact same rebuild=true queue flow as Ctrl+Click', async () => {
  const preflightCalls = [];
  const queuedCalls = [];
  const editor = makeEditor({
    boxes: [
      { id: 'a', frames: 107, prompt: 'First clip', seed: 1, cut: false },
      { id: 'b', frames: 102, prompt: 'Second clip', seed: 2, cut: false },
    ],
    preflightCalls,
    queuedCalls,
  });
  editor.setStatus({ ok: true, boxes: [{ id: 'a', status: 'done' }, { id: 'b', status: 'done' }] });
  editor.select(0);
  assert.equal(editor.boxRebuildButton.hidden, false);

  editor.boxRebuildButton.click();
  await new Promise((r) => setTimeout(r, 15));

  assert.equal(preflightCalls.length, 1);
  assert.deepEqual(preflightCalls[0], { box: 1, count: 1, rebuild: true });
  assert.equal(queuedCalls.length, 1);
  assert.deepEqual(queuedCalls[0][3], { box: 'a', rebuild: true });
});

test('boxRebuildButton hides when a non-main video layer is selected and mirrors disabled state', () => {
  const editor = makeEditor({
    boxes: [
      { id: 'a', frames: 107, prompt: 'First clip', seed: 1, cut: false, layers: [{ id: 'L1', prompt: 'Alt', seed: 5 }] },
      { id: 'b', frames: 102, prompt: 'Second clip', seed: 2, cut: false },
    ],
  });
  editor.setStatus({ ok: true, boxes: [{ id: 'a', status: 'done' }, { id: 'b', status: 'done' }] });
  editor.select(0);
  assert.equal(editor.boxRebuildButton.hidden, false);

  editor.picked = 'L1';
  editor.renderPanelInfo();
  assert.equal(editor.boxRebuildButton.hidden, true);

  editor.picked = null;
  editor.queuing = true;
  editor.renderPanelInfo();
  assert.equal(editor.boxRebuildButton.hidden, false);
  assert.equal(editor.boxRebuildButton.disabled, true);
});
