import test from 'node:test';
import assert from 'node:assert/strict';
import { findAll, installDom } from './fake_dom.mjs';
import * as tracks from '../../web/h3c_tracks.mjs';
import { EditHistory } from '../../web/h3c_history.mjs';
import { TimelineEditor } from '../../web/h3c_timeline_editor.mjs';

function setupDom() {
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
  proto.focus = function focus() { document.activeElement = this; };
  proto.blur = function blur() { if (document.activeElement === this) document.activeElement = null; };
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
    for (let cur = this; cur; cur = cur.parentNode) {
      if (cur.matches?.(selector)) return cur;
    }
    return null;
  };
  proto.querySelectorAll ??= function querySelectorAll(selector) {
    const parts = selector.split(',').map((p) => p.trim()).filter(Boolean);
    return findAll(this, (node) => node !== this && parts.some((p) => node.matches?.(p)));
  };
  proto.querySelector ??= function querySelector(selector) { return this.querySelectorAll(selector)[0] ?? null; };
  proto.scrollIntoView ??= () => {};
  proto.pause ??= () => {};
  proto.play ??= () => Promise.resolve();
  proto.load ??= () => {};
  const patchStyle = (node) => {
    node.style.setProperty ??= function setProperty(k, v) { this[k] = v; };
    node.style.removeProperty ??= function removeProperty(k) { delete this[k]; };
    return node;
  };
  patchStyle(body);
  patchStyle(docEl);
  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => patchStyle(origCreate(tag));
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  globalThis.window = globalThis;
  globalThis.addEventListener ??= () => {};
  globalThis.removeEventListener ??= () => {};
  globalThis.innerWidth = 1440;
  globalThis.innerHeight = 900;
  globalThis.getComputedStyle ??= () => ({ display: 'block', visibility: 'visible' });
  globalThis.CustomEvent ??= class CustomEvent {
    constructor(type, init = {}) { this.type = type; this.bubbles = Boolean(init.bubbles); this.detail = init.detail; }
  };
  return body;
}

function makeMultiTrackDoc({ readOnly = false } = {}) {
  return {
    version: 1,
    ...(readOnly ? { requires: ['future-unknown-feature'] } : {}),
    prompt: '',
    tracks: [
      { id: 'v1', name: 'V1', type: 'video' },
      { id: 'v2', name: 'V2', type: 'video' },
    ],
    boxes: [
      { id: 'a1', track: 'v1', start: 0, frames: 48, exact: true, cut: true, prompt: 'V1 clip 1', seed: 11, memory: 'off' },
      { id: 'a2', track: 'v1', start: 60, frames: 48, exact: true, cut: true, prompt: 'V1 clip 2', seed: 12, memory: 'off' },
      { id: 'a3', track: 'v1', start: 108, frames: 48, exact: true, cut: true, prompt: 'V1 clip 3', seed: 13, memory: 'off' },
      { id: 'b1', track: 'v2', start: 24, frames: 48, exact: true, cut: true, prompt: 'V2 clip 1', seed: 21, memory: 'off' },
      { id: 'b2', track: 'v2', start: 84, frames: 48, exact: true, cut: true, prompt: 'V2 clip 2', seed: 22, memory: 'off' },
    ],
  };
}

function makeEditor(doc) {
  const body = setupDom();
  let text = JSON.stringify(doc);
  let editor = null;
  const rawHistory = new EditHistory(text);
  const calls = { undoStep: 0, writes: 0 };
  const history = {
    get index() { return rawHistory.index; },
    get entries() { return rawHistory.entries; },
    undo() {
      const prev = rawHistory.jump(rawHistory.index - 1);
      if (prev == null) return false;
      text = prev;
      editor?.load();
      return true;
    },
    redo() {
      const next = rawHistory.jump(rawHistory.index + 1);
      if (next == null) return false;
      text = next;
      editor?.load();
      return true;
    },
  };
  const host = {
    get text() { return text; },
    read: () => text,
    write: (value) => {
      text = value;
      calls.writes += 1;
      rawHistory.record(value, 'Edit', 'active-group');
    },
    context: () => 22,
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    viewUrl: (file) => `/view?filename=${file?.filename ?? ''}`,
    changed() {},
    hasVideo: () => true,
    feeding: () => false,
    undoStep: () => {
      calls.undoStep += 1;
      rawHistory.endGroup();
    },
    refresh: async () => {},
    queue: async () => {},
    queueSteps: async () => {},
    listLoras: async () => ['style_a.safetensors'],
  };
  editor = new TimelineEditor(host);
  body.append(editor.root, editor.expandedTimeline.root);
  return { editor, host, history, calls };
}

test('tracks.moveBounds computes per-track bounds for single and multi-select in Track Mode', () => {
  const doc = makeMultiTrackDoc();
  // a1 (idx 0) is first on V1, b1 (idx 3) is first on V2 (even though global index is 3 > 0)
  assert.deepEqual(tracks.moveBounds(doc, [3]), { canMoveEarlier: false, canMoveLater: true });
  assert.deepEqual(tracks.moveBounds(doc, [0, 3]), { canMoveEarlier: false, canMoveLater: true });
  // [a1, a2] on V1 + [b1] on V2: none has an unselected predecessor on its track, all have an unselected successor
  assert.deepEqual(tracks.moveBounds(doc, [0, 1, 3]), { canMoveEarlier: false, canMoveLater: true });
  // [a3] on V1 + [b2] on V2: both last on their tracks -> canMoveEarlier true, canMoveLater false
  assert.deepEqual(tracks.moveBounds(doc, [2, 4]), { canMoveEarlier: true, canMoveLater: false });
  // [a1, a3] non-contiguous on V1: a3 can move earlier past a2, a1 can move later past a2
  assert.deepEqual(tracks.moveBounds(doc, [0, 2]), { canMoveEarlier: true, canMoveLater: true });
  // All clips on both tracks selected -> neither direction can move
  assert.deepEqual(tracks.moveBounds(doc, [0, 1, 2, 3, 4]), { canMoveEarlier: false, canMoveLater: false });
});

test('TrackEditor.move moves all selected clips per track, preserves gaps, keeps selection, and reverts in one undo step', () => {
  const { editor, history } = makeEditor(makeMultiTrackDoc());
  // Select a2, a3 on V1 (gap 12 between a1[0..48] and a2[60..108], gap 0 between a2 and a3[108..156])
  // and b2 on V2 (gap 12 between b1[24..72] and b2[84..132])
  const beforeHistoryIdx = history.index;
  editor.selected = 1;
  editor.selectedIds = new Set(['a2', 'a3', 'b2']);
  editor.renderPanel();

  // Move earlier
  editor.move(-1);

  const byId = (id) => editor.state.boxes.find((b) => b.id === id);
  // On V1: a2 swaps past a1 (preserving 12f gap), then a3 swaps past a1 (preserving 0f gap):
  // a2 -> 0..48, a3 -> 60..108 (gap 12), a1 -> 108..156 (gap 0)
  assert.equal(byId('a2').start, 0);
  assert.equal(byId('a3').start, 60);
  assert.equal(byId('a1').start, 108);
  // On V2: b2 swaps past b1 (preserving 12f gap): b2 -> 24..72, b1 -> 84..132
  assert.equal(byId('b2').start, 24);
  assert.equal(byId('b1').start, 84);
  // Selection preserved across all moved IDs
  assert.deepEqual([...editor.selectedIds].sort(), ['a2', 'a3', 'b2']);
  // Exactly one undo step recorded
  assert.equal(history.index, beforeHistoryIdx + 1);

  // Single undo restores every clip across both tracks
  assert.equal(history.undo(), true);
  assert.equal(byId('a1').start, 0);
  assert.equal(byId('a2').start, 60);
  assert.equal(byId('a3').start, 108);
  assert.equal(byId('b1').start, 24);
  assert.equal(byId('b2').start, 84);

  // Now test Move later on [a1, a2] on V1 and [b1] on V2
  editor.selected = 0;
  editor.selectedIds = new Set(['a1', 'a2', 'b1']);
  editor.move(1);
  // On V1: a2 swaps past a3 (a3->60, a2->108), then a1 swaps past a3 (a3->0, a1->60)
  assert.equal(byId('a3').start, 0);
  assert.equal(byId('a1').start, 60);
  assert.equal(byId('a2').start, 108);
  // On V2: b1 swaps past b2 (b2->24, b1->84)
  assert.equal(byId('b2').start, 24);
  assert.equal(byId('b1').start, 84);
  assert.deepEqual([...editor.selectedIds].sort(), ['a1', 'a2', 'b1']);
});

test('Expanded Timeline multi-select switches Edit to Bulk Edit, toggles docked bulk drawer, disables + Video, and coordinates drawers', () => {
  const { editor } = makeEditor(makeMultiTrackDoc());
  const et = editor.expandedTimeline;
  et.setActive(true);

  // Open single-clip composer first
  editor.select(0);
  et.openClipComposer(0, null, et._ctxEditBtn);
  assert.ok(et._composerEl, 'Single-clip composer opens for 1 clip');
  assert.equal(et._ctxEditBtn.textContent, 'Edit');
  assert.equal(et._ctxAddVidBtn.disabled, false);

  // Select 3 clips across V1 and V2: a1, a2, b1
  editor.selected = 0;
  editor.selectedIds = new Set(['a1', 'a2', 'b1']);
  et.render();

  // Single-clip composer closes automatically on multi-select; bulk drawer stays closed until user clicks Bulk Edit
  assert.equal(et._composerEl, null, 'Floating composer closes when entering multi-select');
  assert.equal(et.bulkDrawerHost.hidden, true, 'Bulk drawer does not auto-open on multi-select');
  assert.equal(et._ctxClipTag.textContent, '3 clips');
  assert.equal(et._ctxEditBtn.textContent, 'Bulk Edit');
  assert.equal(et._ctxEditBtn.dataset.action, 'toggle-bulk-drawer');
  assert.equal(et._ctxEditBtn.getAttribute('aria-expanded'), 'false');

  // + Video disabled with single-clip tooltip and click guarded
  assert.equal(et._ctxAddVidBtn.disabled, true);
  assert.match(et._ctxAddVidBtn.title, /single clip/i);
  let addVideoCalled = false;
  editor.addVideo = () => { addVideoCalled = true; };
  et._ctxAddVidBtn.disabled = false; // simulate forced click to verify handler guard
  et._ctxAddVidBtn.click();
  assert.equal(addVideoCalled, false, '+ Video click handler must guard against multi-select');

  // Per-track Move arrows: [a1, a2] on V1 and [b1] on V2 have no unselected predecessor -> Move earlier disabled, Move later enabled
  assert.equal(et._ctxMoveLeft.disabled, true, 'Move earlier disabled when every selected clip is at track start');
  assert.equal(et._ctxMoveRight.disabled, false, 'Move later enabled when a selected clip has an unselected successor');

  // Clicking Bulk Edit opens the docked Bulk Inspector drawer and NOT the single-clip composer
  et._ctxEditBtn.click();
  assert.equal(et._composerEl, null, 'Bulk Edit must never open single-clip composer');
  assert.equal(et.bulkDrawerHost.hidden, false, 'Bulk drawer host opens');
  assert.equal(editor.bulkInspector.root.parentNode, et.bulkDrawerHost, 'BulkInspector reparented into .h3cet-bulk-host');
  assert.equal(editor.bulkInspector.root.hidden, false, 'BulkInspector visible in drawer');
  assert.equal(editor.bulkInspector.closeBtn.hidden, false, 'Drawer close button visible in Expanded mode');
  assert.equal(et._ctxEditBtn.getAttribute('aria-expanded'), 'true');
  assert.equal(et._ctxEditBtn.getAttribute('aria-pressed'), 'true');

  // Apply a bulk edit directly from the docked drawer
  editor.bulkInspector.framesInput.value = '64';
  editor.bulkInspector.framesInput.fire('change');
  assert.equal(editor.state.boxes.find((b) => b.id === 'a1').frames, 64);
  assert.equal(editor.state.boxes.find((b) => b.id === 'a2').frames, 64);
  assert.equal(editor.state.boxes.find((b) => b.id === 'b1').frames, 64);
  assert.equal(editor.state.boxes.find((b) => b.id === 'a3').frames, 48);

  // Mutual exclusion with Timeline Index drawer (.h3cet-index-host)
  editor.timelineIndex.setOpen(true);
  assert.equal(et.indexDrawerHost.hidden, false, 'Index drawer opens');
  assert.equal(et.bulkDrawerHost.hidden, true, 'Bulk drawer closes when Index drawer opens');
  et._ctxEditBtn.click();
  assert.equal(et.bulkDrawerHost.hidden, false, 'Bulk drawer re-opens');
  assert.equal(editor.timelineIndex.open, false, 'Index drawer closes when Bulk drawer opens');
  assert.equal(et.indexDrawerHost.hidden, true, 'Index drawer host hides when Bulk drawer opens');

  // Returning to single-clip selection auto-closes bulk drawer, restores focus, and switches button back to Edit
  editor.bulkInspector.clearBtn.focus();
  assert.equal(document.activeElement, editor.bulkInspector.clearBtn);
  editor.clearSelection();
  assert.equal(et.bulkDrawerHost.hidden, true, 'Bulk drawer auto-closes on return to single clip');
  assert.equal(et._ctxEditBtn.textContent, 'Edit');
  assert.equal(et._ctxEditBtn.dataset.action, 'open-composer');
  assert.equal(document.activeElement, et._ctxEditBtn, 'Focus restores to context bar Edit button');

  // Switching back to Compact view remounts BulkInspector cleanly into panelEl and preserves selection
  editor.selected = 0;
  editor.selectedIds = new Set(['a1', 'a2']);
  et.render();
  et._ctxEditBtn.click();
  assert.equal(editor.bulkInspector.root.parentNode, et.bulkDrawerHost);

  et.setActive(false);
  editor.renderPanel();
  assert.equal(editor.bulkInspector.root.parentNode, editor.panelEl, 'BulkInspector remounted into Compact panelEl');
  assert.equal(editor.panelEl.firstChild, editor.bulkInspector.root, 'BulkInspector restored at top of Compact panelEl');
  assert.equal(editor.bulkInspector.closeBtn.hidden, true, 'Drawer close button hidden in Compact view');
  assert.equal(editor.bulkInspector.root.hidden, false, 'BulkInspector remains visible for multi-select in Compact view');
  assert.deepEqual([...editor.selectedIds].sort(), ['a1', 'a2']);
  // Compact toolbar Move arrows also reflect per-track bounds ([a1, a2] on V1 cannot move earlier, can move later)
  assert.equal(editor.leftButton.disabled, true, 'Compact Move earlier disabled at track start');
  assert.equal(editor.rightButton.disabled, false, 'Compact Move later enabled when successor exists');
});

test('Read-only timelines keep Bulk Edit inputs, + Video, and Move arrows disabled in Expanded Timeline', () => {
  const { editor } = makeEditor(makeMultiTrackDoc({ readOnly: true }));
  const et = editor.expandedTimeline;
  et.setActive(true);
  editor.selected = 1;
  editor.selectedIds = new Set(['a2', 'b2']);
  et.render();

  assert.equal(et._ctxEditBtn.textContent, 'Bulk Edit');
  assert.equal(et._ctxAddVidBtn.disabled, true);
  assert.equal(et._ctxMoveLeft.disabled, true);
  assert.equal(et._ctxMoveRight.disabled, true);

  et._ctxEditBtn.click();
  assert.equal(et.bulkDrawerHost.hidden, false);
  assert.equal(editor.bulkInspector.framesInput.disabled, true);
  assert.equal(editor.bulkInspector.exactInput.disabled, true);
  assert.equal(editor.bulkInspector.joinSelect.disabled, true);
  assert.equal(editor.bulkInspector.seedModeSelect.disabled, true);
  assert.equal(editor.bulkInspector.memorySelect.disabled, true);
  assert.equal(editor.bulkInspector.loraAddBtn.disabled, true);
});
