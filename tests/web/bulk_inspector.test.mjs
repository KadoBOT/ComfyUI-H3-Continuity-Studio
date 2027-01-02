import assert from 'node:assert/strict';
import test from 'node:test';
import { installDom, findAll } from './fake_dom.mjs';
import { TimelineEditor } from '../../web/h3c_timeline_editor.mjs';
import { openBatchRenderDialog } from '../../web/h3c_batch_render.mjs';
import { EditHistory } from '../../web/h3c_history.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import * as tracks from '../../web/h3c_tracks.mjs';
import {
  ATTRIBUTE_GROUPS,
  extractClipAttributes,
  summarizeBulkSelection,
  applyBulkFrames,
  applyBulkExact,
  applyBulkRetime,
  applyBulkJoin,
  applyBulkColor,
  applyPasteAttributes,
  describeAttributePreview,
  openPasteAttributesDialog,
} from '../../web/h3c_bulk_inspector.mjs';
import { getActiveModalLayers } from '../../web/h3c_focus_trap.mjs';
import { FLF_REFMODS_COPY } from '../../web/h3c_copy.mjs';
import { Studio } from '../../web/h3c_studio.mjs';

function setupDom() {
  installDom();
  const body = document.createElement('body');
  document.body = body;
  const proto = Object.getPrototypeOf(body);
  proto.showModal ??= function showModal() { this.open = true; };
  proto.close ??= function close(value) {
    if (value !== undefined) this.returnValue = String(value);
    if (!this.open) return;
    this.open = false;
    this.dispatchEvent({ type: 'close', bubbles: false, preventDefault() {}, stopPropagation() {} });
  };
  proto.focus ??= function focus() { document.activeElement = this; };
  proto.getBoundingClientRect ??= () => ({ left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100 });
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
  proto.querySelectorAll ??= function querySelectorAll(selector) {
    if (selector === 'button') return findAll(this, (n) => n.tagName === 'BUTTON');
    return [];
  };
  proto.querySelector ??= () => null;
  proto.matches ??= () => false;
  proto.setCustomValidity ??= () => {};
  proto.pause ??= () => {};
  proto.load ??= () => {};
  proto.play ??= () => Promise.resolve();
  const origCreate = document.createElement.bind(document);
  document.createElement = function (...args) {
    const node = origCreate(...args);
    if (node.style && typeof node.style.removeProperty !== 'function') {
      node.style.removeProperty = (k) => { delete node.style[k]; };
      node.style.setProperty ??= (k, v) => { node.style[k] = v; };
    }
    return node;
  };
  return body;
}

function makeHistoryEditor(doc, hostOverrides = {}) {
  setupDom();
  let text = JSON.stringify(doc);
  let editor = null;
  const calls = { undoStep: 0, writes: 0, queueSteps: [], preflightOpts: [] };
  const rawHistory = new EditHistory(text);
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
    connected: () => ({ images: [], audios: [] }),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    changed() {},
    hasVideo: () => true,
    feeding: () => false,
    undoStep: () => {
      calls.undoStep += 1;
      rawHistory.endGroup();
    },
    refresh: async () => {},
    queue: async () => {},
    queueSteps: async (steps) => { calls.queueSteps.push(steps); },
    listLoras: async () => ['style_a.safetensors', 'style_b.safetensors'],
    ...hostOverrides,
  };
  editor = new TimelineEditor(host);
  editor.loraChoices = ['style_a.safetensors', 'style_b.safetensors'];
  return { editor, host, history, calls };
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

function makeFiveClipDoc() {
  return {
    version: 1,
    prompt: '',
    boxes: [
      { id: 'b1', frames: 73, cut: true, prompt: 'Clip 1 prompt', beat: 'Beat 1', seed: 101, memory: 'off', first: 'image1', last: '' },
      { id: 'b2', frames: 68, cut: false, prompt: 'Clip 2 prompt', beat: 'Beat 2', seed: 202, memory: 'scene', seed_mode: 'randomize', flf_refmods: true, lora_overrides: [{ name: 'style_a.safetensors', strength_model: 0.8, enabled: true }], first: '', last: '' },
      { id: 'b3', frames: 85, cut: true, prompt: 'Clip 3 prompt', beat: 'Beat 3', seed: 303, memory: 'scene', exact: true, first: '', last: '' },
      { id: 'b4', frames: 68, cut: false, prompt: 'Clip 4 prompt', beat: 'Beat 4', seed: 404, memory: 'scene_tail', first: '', last: '' },
      { id: 'b5', frames: 68, cut: false, prompt: 'Clip 5 prompt', beat: 'Beat 5', seed: 505, memory: 'off', first: '', last: '' },
    ],
  };
}

test('selecting 2+ clips switches renderPanel() to bulk edit mode with accurate shared and Mixed states', () => {
  const { editor } = makeHistoryEditor(makeFiveClipDoc());

  // Single clip initially: bulk panel hidden, single panel head visible.
  assert.equal(editor.bulkInspector.root.hidden, true);
  assert.equal(editor._panelHeadEl.hidden, false);

  // Select 3 clips with differing values (b2, b3, b4).
  editor.setSelectedIds(['b2', 'b3', 'b4']);
  assert.equal(editor.bulkInspector.root.hidden, false);
  assert.equal(editor._panelHeadEl.hidden, true);
  assert.equal(editor.bulkInspector.titleLabel.textContent, '3 clips selected');
  assert.equal(editor.bulkInspector.framesInput.placeholder, 'Mixed');
  assert.equal(editor.bulkInspector.framesInput.value, '');
  assert.equal(editor.bulkInspector.exactInput.indeterminate, true);
  assert.equal(editor.bulkInspector.flfInput.indeterminate, true);
  assert.equal(editor.bulkInspector.joinSelect.value, '__h3c_mixed__');
  assert.equal(editor.bulkInspector.seedModeSelect.value, '__h3c_mixed__');
  assert.equal(editor.bulkInspector.memorySelect.value, '__h3c_mixed__');
  assert.equal(editor.bulkInspector.loraMixedRow.hidden, false);

  // Select 2 clips with matching length, exact, cut, seed_mode, flf_refmods (b4, b5).
  editor.setSelectedIds(['b4', 'b5']);
  assert.equal(editor.bulkInspector.titleLabel.textContent, '2 clips selected');
  assert.equal(editor.bulkInspector.framesInput.value, '68');
  assert.equal(editor.bulkInspector.framesInput.placeholder, '');
  assert.equal(editor.bulkInspector.exactInput.indeterminate, false);
  assert.equal(editor.bulkInspector.exactInput.checked, false);
  assert.equal(editor.bulkInspector.joinSelect.value, 'continue');
  assert.equal(editor.bulkInspector.seedModeSelect.value, 'fixed');
  assert.equal(editor.bulkInspector.flfInput.indeterminate, false);
  assert.equal(editor.bulkInspector.flfInput.checked, false);
  assert.equal(editor.bulkInspector.memorySelect.value, '__h3c_mixed__');

  // Clear Selection returns to single-clip inspector.
  editor.bulkInspector.clearBtn.click();
  assert.equal(editor.selectedIds.size, 1);
  assert.equal(editor.bulkInspector.root.hidden, true);
  assert.equal(editor._panelHeadEl.hidden, false);
});

test('bulk edits update all eligible selected clips in one undo step and snap to H3 frame grid', () => {
  const { editor, history } = makeHistoryEditor(makeFiveClipDoc());
  editor.setSelectedIds(['b2', 'b3', 'b4', 'b5']);

  // Bulk frame length edit: 100 frames snaps to H3 grid (102 for continuing, 107 for fresh/cut)
  editor.bulkInspector.framesInput.value = '100';
  editor.bulkInspector.framesInput.fire('change');
  assert.equal(editor.state.boxes[1].frames, 102); // b2 continuing
  assert.equal(editor.state.boxes[2].frames, 100); // b3 has exact: true
  assert.equal(editor.state.boxes[3].frames, 102); // b4 continuing
  assert.equal(editor.state.boxes[4].frames, 102); // b5 continuing
  // Prompts, beats, first frames untouched
  assert.equal(editor.state.boxes[1].prompt, 'Clip 2 prompt');
  assert.equal(editor.state.boxes[2].beat, 'Beat 3');

  // Single Undo restores ALL 4 clips to their prior frame lengths!
  assert.equal(history.undo(), true);
  assert.equal(editor.state.boxes[1].frames, 68);
  assert.equal(editor.state.boxes[2].frames, 85);
  assert.equal(editor.state.boxes[3].frames, 68);
  assert.equal(editor.state.boxes[4].frames, 68);

  // Bulk seed mode, visual memory, FLF2VA, and Roll seeds each take 1 undo step.
  editor.setSelectedIds(['b2', 'b3', 'b4']);
  editor.bulkInspector.seedModeSelect.value = 'randomize';
  editor.bulkInspector.seedModeSelect.fire('change');
  assert.deepEqual([1, 2, 3].map((i) => editor.state.boxes[i].seed_mode), ['randomize', 'randomize', 'randomize']);
  assert.equal(history.undo(), true);
  assert.equal(editor.state.boxes[2].seed_mode, undefined);

  editor.setSelectedIds(['b2', 'b3', 'b4']);
  editor.bulkInspector.memorySelect.value = 'scene_tail';
  editor.bulkInspector.memorySelect.fire('change');
  assert.deepEqual([1, 2, 3].map((i) => editor.state.boxes[i].memory), ['scene_tail', 'scene_tail', 'scene_tail']);
  assert.equal(history.undo(), true);
  assert.equal(editor.state.boxes[1].memory, 'scene');

  editor.setSelectedIds(['b2', 'b3', 'b4']);
  editor.bulkInspector.flfInput.checked = true;
  editor.bulkInspector.flfInput.fire('change');
  assert.deepEqual([1, 2, 3].map((i) => Boolean(editor.state.boxes[i].flf_refmods)), [true, true, true]);
  assert.equal(history.undo(), true);
  assert.equal(Boolean(editor.state.boxes[2].flf_refmods), false);

  const prevSeeds = [1, 2, 3].map((i) => editor.state.boxes[i].seed);
  editor.setSelectedIds(['b2', 'b3', 'b4']);
  editor.bulkInspector.rollSeedsBtn.click();
  const nextSeeds = [1, 2, 3].map((i) => editor.state.boxes[i].seed);
  assert.notDeepEqual(nextSeeds, prevSeeds);
  assert.equal(history.undo(), true);
  assert.deepEqual([1, 2, 3].map((i) => editor.state.boxes[i].seed), prevSeeds);
});

test('bulk LoRA add and clear update all eligible selected clips in one undo step', () => {
  const { editor, history } = makeHistoryEditor(makeFiveClipDoc());
  editor.setSelectedIds(['b4', 'b5']);

  editor.bulkInspector.loraAddBtn.click();
  assert.equal(editor.state.boxes[3].lora_overrides?.length, 1);
  assert.equal(editor.state.boxes[4].lora_overrides?.length, 1);
  assert.equal(editor.state.boxes[3].lora_overrides[0].name, 'style_a.safetensors');
  assert.equal(editor.state.boxes[4].lora_overrides[0].name, 'style_a.safetensors');

  assert.equal(history.undo(), true);
  assert.equal(editor.state.boxes[3].lora_overrides, undefined);
  assert.equal(editor.state.boxes[4].lora_overrides, undefined);
});

test('guardrails: skip imported clips on length/exact edits, skip Clip 1 on cut/join, validate continueAfterStack', () => {
  const doc = {
    version: 1,
    prompt: '',
    boxes: [
      { id: 'b1', frames: 73, cut: true, prompt: 'p1', seed: 1, layers: [{ id: 'l1', prompt: 'alt', seed: 9 }], switch: { cuts: [{ at: 24, to: 'l1' }], fade: 0, sound: 'screen' } },
      { id: 'b2', frames: 73, cut: true, prompt: 'p2', seed: 2 },
      { id: 'b3', frames: 90, cut: true, imported: true, imported_frames: 90, prompt: 'imp', seed: 3 },
      { id: 'b4', frames: 73, cut: true, prompt: 'p4', seed: 4 },
    ],
  };
  const { editor } = makeHistoryEditor(doc);
  editor.setSelectedIds(['b1', 'b2', 'b3', 'b4']);

  // Bulk length edit skips imported clip b3 and displays note.
  editor.bulkInspector.framesInput.value = '107';
  editor.bulkInspector.framesInput.fire('change');
  assert.equal(editor.state.boxes[2].frames, 90);
  assert.equal(editor.state.boxes[3].frames, 107);
  assert.match(editor.bulkInspector.noticeEl.textContent, /Skipped 1 imported clip/);

  // Bulk exact length edit skips imported clip b3.
  editor.bulkInspector.exactInput.checked = true;
  editor.bulkInspector.exactInput.fire('change');
  assert.equal(Boolean(editor.state.boxes[2].exact), false);
  assert.equal(Boolean(editor.state.boxes[3].exact), true);
  assert.match(editor.bulkInspector.noticeEl.textContent, /Skipped 1 imported clip/);

  // Bulk join edit to Continue skips Clip 1 AND keeps b2 as Cut because b1 is a multi-video stack!
  editor.bulkInspector.joinSelect.value = 'continue';
  editor.bulkInspector.joinSelect.fire('change');
  assert.equal(editor.state.boxes[0].cut, true); // Clip 1 skipped
  assert.equal(editor.state.boxes[1].cut, true); // b2 blocked by continueAfterStack(b1)
  assert.equal(editor.state.boxes[3].cut, false); // b4 allowed to continue
  assert.match(editor.bulkInspector.noticeEl.textContent, /Skipped Clip 1/);
  assert.match(editor.bulkInspector.noticeEl.textContent, /multi-video stack/);
});

test('readOnly and promptDraftsReady() === false disable bulk controls and block mutations', () => {
  const roDoc = { ...makeFiveClipDoc(), requires: ['future-feature-99'] };
  const { editor: roEditor } = makeHistoryEditor(roDoc);
  roEditor.setSelectedIds(['b2', 'b3']);
  assert.ok(roEditor.readOnly.length > 0);
  assert.equal(roEditor.bulkInspector.framesInput.disabled, true);
  assert.equal(roEditor.bulkInspector.exactInput.disabled, true);
  assert.equal(roEditor.bulkInspector.joinSelect.disabled, true);
  assert.equal(roEditor.bulkInspector.seedModeSelect.disabled, true);
  assert.equal(roEditor.bulkInspector.rollSeedsBtn.disabled, true);
  assert.equal(roEditor.bulkInspector.memorySelect.disabled, true);
  assert.equal(roEditor.bulkInspector.flfInput.disabled, true);
  assert.equal(roEditor.bulkInspector.pasteBtn.disabled, true);
  assert.equal(roEditor.bulkInspector.duplicateBtn.disabled, true);
  assert.equal(roEditor.bulkInspector.renderBtn.disabled, true);
  assert.equal(roEditor.applyBulkMutation(() => true), false);

  const { editor } = makeHistoryEditor(makeFiveClipDoc());
  editor.setSelectedIds(['b2', 'b3']);
  editor.promptDraftsReady = () => false;
  editor.renderPanel();
  assert.equal(editor.bulkInspector.framesInput.disabled, true);
  assert.equal(editor.bulkInspector.pasteBtn.disabled, true);
  assert.equal(editor.applyBulkMutation(() => true), false);
});

test('Copy Attributes (Ctrl+Shift+C) and Paste Attributes (Ctrl+Shift+V) modal preserve prompts and undo in one step', async () => {
  const { editor, history } = makeHistoryEditor(makeFiveClipDoc());

  // Select Clip 2 and copy attributes via Ctrl+Shift+C.
  editor.select(1);
  editor.root.dispatchEvent({
    type: 'keydown',
    key: 'C',
    ctrlKey: true,
    shiftKey: true,
    altKey: false,
    target: editor.root,
    preventDefault() {},
    stopPropagation() {},
  });
  assert.ok(editor.attributeClipboard);
  assert.equal(editor.attributeClipboard.sourceId, 'b2');
  assert.equal(editor.attributeClipboard.memory, 'scene');
  assert.equal(editor.attributeClipboard.seed_mode, 'randomize');
  assert.equal(editor.attributeClipboard.lora_overrides.length, 1);

  // Select Clips 4 and 5 and trigger Paste Attributes via Ctrl+Shift+V.
  editor.setSelectedIds(['b4', 'b5']);
  const pastePromise = editor.pasteAttributes();
  await flush();
  const dialogs = findAll(document.body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3cb-paste-dialog'));
  assert.equal(dialogs.length, 1);
  const dialog = dialogs[0];

  // Uncheck 'length' and 'join' so only seed_mode, memory, flf_refmods, lora_overrides are pasted.
  const checkboxes = findAll(dialog, (n) => n.tagName === 'INPUT' && n.type === 'checkbox');
  const lengthCb = checkboxes.find((c) => c.dataset.group === 'length');
  const joinCb = checkboxes.find((c) => c.dataset.group === 'join');
  lengthCb.checked = false;
  lengthCb.fire('change');
  joinCb.checked = false;
  joinCb.fire('change');

  const pasteBtn = findAll(dialog, (n) => n.tagName === 'BUTTON' && n.textContent === 'Paste Attributes')[0];
  pasteBtn.click();
  const changed = await pastePromise;
  assert.equal(changed, true);

  // Verify chosen groups applied to b4 and b5, while prompts/beats/first/last stayed intact.
  for (const idx of [3, 4]) {
    assert.equal(editor.state.boxes[idx].memory, 'scene');
    assert.equal(editor.state.boxes[idx].seed_mode, 'randomize');
    assert.equal(editor.state.boxes[idx].flf_refmods, true);
    assert.equal(editor.state.boxes[idx].lora_overrides?.[0]?.name, 'style_a.safetensors');
  }
  assert.equal(editor.state.boxes[3].prompt, 'Clip 4 prompt');
  assert.equal(editor.state.boxes[4].prompt, 'Clip 5 prompt');
  assert.equal(editor.state.boxes[3].beat, 'Beat 4');
  assert.equal(editor.state.boxes[4].beat, 'Beat 5');

  // Single Undo restores both b4 and b5.
  assert.equal(history.undo(), true);
  assert.equal(editor.state.boxes[3].memory, 'scene_tail');
  assert.equal(editor.state.boxes[4].memory, 'off');
  assert.equal(editor.state.boxes[3].lora_overrides, undefined);
  assert.equal(editor.state.boxes[4].lora_overrides, undefined);
});

test('Copy/Paste Attributes and multi-clip duplicate() work identically in multi-track mode', async () => {
  const doc = makeFiveClipDoc();
  tracks.enableTracks(doc);
  const { editor, history } = makeHistoryEditor(doc);
  assert.equal(tracks.enabled(editor.state), true);

  // Copy from Clip 2 and paste onto Clips 4 and 5.
  editor.select(1);
  editor.copyAttributes();
  editor.setSelectedIds(['b4', 'b5']);
  const changed = await editor.pasteAttributes({ groups: ['memory', 'seed_mode', 'lora_overrides'], skipDialog: true });
  assert.equal(changed, true);
  assert.equal(editor.state.boxes[3].memory, 'scene');
  assert.equal(editor.state.boxes[4].memory, 'scene');
  assert.equal(editor.state.boxes[3].seed_mode, 'randomize');
  assert.equal(editor.state.boxes[4].lora_overrides?.[0]?.name, 'style_a.safetensors');

  // Undo paste in one step.
  assert.equal(history.undo(), true);
  assert.equal(editor.state.boxes[3].memory, 'scene_tail');
  assert.equal(editor.state.boxes[4].memory, 'off');

  // Multi-clip duplicate in multi-track mode duplicates all selected clips in timeline order in one undo step.
  editor.setSelectedIds(['b1', 'b2']);
  const beforeCount = editor.state.boxes.length;
  editor.duplicate();
  assert.equal(editor.state.boxes.length, beforeCount + 2);
  assert.equal(editor.selectedIds.size, 2);
  const copies = editor.state.boxes.filter((b) => editor.selectedIds.has(b.id));
  assert.deepEqual(copies.map((b) => b.prompt), ['Clip 1 prompt', 'Clip 2 prompt']);
  assert.ok(copies[0].start < copies[1].start);

  assert.equal(history.undo(), true);
  assert.equal(editor.state.boxes.length, beforeCount);
});

test('multi-clip duplicate() in single-track mode duplicates selected clips together in timeline order in one undo step', () => {
  const { editor, history } = makeHistoryEditor(makeFiveClipDoc());
  editor.setSelectedIds(['b1', 'b3']);
  editor.duplicate();

  assert.equal(editor.state.boxes.length, 7);
  // Inserted right after b3 (index 2) at indices 3 and 4 in timeline order.
  assert.equal(editor.state.boxes[3].prompt, 'Clip 1 prompt');
  assert.equal(editor.state.boxes[4].prompt, 'Clip 3 prompt');
  assert.equal(editor.selectedIds.size, 2);
  assert.equal(editor.selectedIds.has(editor.state.boxes[3].id), true);
  assert.equal(editor.selectedIds.has(editor.state.boxes[4].id), true);

  assert.equal(history.undo(), true);
  assert.equal(editor.state.boxes.length, 5);
});

test('openBatchRenderDialog initialSelectedIds and editor.queueSelected() pre-check only selected clips plus locked continuity dependencies', async () => {
  const plan = {
    ok: true,
    order: ['b1', 'b2', 'b3', 'b4'],
    unrendered_count: 0,
    outdated_items: [
      { key: 'box:b2', kind: 'box', id: 'b2', number: 2, label: 'Clip 2', reason: 'Prompt changed', deferred: false },
    ],
    rendered_items: [
      { key: 'box:b1', kind: 'box', id: 'b1', number: 1, label: 'Clip 1', reason: '', deferred: false },
      { key: 'box:b3', kind: 'box', id: 'b3', number: 3, label: 'Clip 3', reason: '', deferred: false },
      { key: 'box:b4', kind: 'box', id: 'b4', number: 4, label: 'Clip 4', reason: '', deferred: false },
    ],
    box_meta: {
      b1: { id: 'b1', number: 1, status: 'done', incompatible_rebuild: false, required_continuations: [], upstream_prerequisites: [], memory_loop_dependents: [] },
      b2: { id: 'b2', number: 2, status: 'outdated', incompatible_rebuild: true, incompatible_reason: 'Length changed', required_continuations: ['b3'], upstream_prerequisites: [], memory_loop_dependents: [] },
      b3: { id: 'b3', number: 3, status: 'done', incompatible_rebuild: false, required_continuations: [], upstream_prerequisites: [], memory_loop_dependents: [] },
      b4: { id: 'b4', number: 4, status: 'done', incompatible_rebuild: false, required_continuations: [], upstream_prerequisites: [], memory_loop_dependents: [] },
    },
    layers_meta: [],
    bridges_meta: [],
  };

  const { editor, calls } = makeHistoryEditor(makeFiveClipDoc(), {
    batchPreflight: async (opts) => {
      calls.preflightOpts.push(opts);
      return { plan, isUnchanged: () => true };
    },
  });
  editor.status = { ok: true, boxes: [] };
  editor.stale = false;
  editor.setSelectedIds(['b2']);

  const queuePromise = editor.queueSelected();
  await flush();
  assert.deepEqual(calls.preflightOpts[0], { includeAll: true });

  const dialog = findAll(document.body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3cb-batch-dialog'))[0];
  assert.ok(dialog);
  const cbs = findAll(dialog, (n) => n.tagName === 'INPUT' && n.dataset.key);
  const byKey = Object.fromEntries(cbs.map((c) => [c.dataset.key, c]));

  // Only b2 is user-selected, b3 is locked required dependent of b2, b1 and b4 remain UNCHECKED!
  assert.equal(byKey['box:b1'].checked, false);
  assert.equal(byKey['box:b2'].checked, true);
  assert.equal(byKey['box:b3'].checked, true);
  assert.equal(byKey['box:b3'].disabled, true);
  assert.equal(byKey['box:b4'].checked, false);

  const renderBtn = findAll(dialog, (n) => n.tagName === 'BUTTON' && n.classList.contains('h3cb-btn-primary'))[0];
  renderBtn.click();
  await queuePromise;

  assert.equal(calls.queueSteps.length, 1);
  assert.deepEqual(calls.queueSteps[0].map((s) => s.id), ['b2', 'b3']);
});

test('expanded timeline _renderControlBar() exposes Copy Attrs, Paste Attrs, and Render Selected buttons', () => {
  const { editor } = makeHistoryEditor(makeFiveClipDoc());
  const et = editor.expandedTimeline;
  editor.setSelectedIds(['b2', 'b3']);
  et._renderControlBar(editor.state, 1, editor.state.boxes[1]);

  assert.equal(et._ctxCopyAttrsBtn.hidden, false);
  assert.equal(et._ctxPasteAttrsBtn.hidden, false);
  assert.equal(et._ctxRenderSelBtn.hidden, false);
  assert.equal(et._ctxCopyAttrsBtn.disabled, false);
  assert.equal(et._ctxPasteAttrsBtn.disabled, true); // no clipboard yet
  assert.equal(et._ctxRenderSelBtn.disabled, false);
  assert.equal(et._ctxDupBtn.textContent, 'Duplicate (2)');

  editor.copyAttributes();
  et._renderControlBar(editor.state, 1, editor.state.boxes[1]);
  assert.equal(et._ctxPasteAttrsBtn.disabled, false);
});

test('expanded timeline _renderControlBar() collapses secondary actions into More menu at or below 1320px and keeps state synchronized', () => {
  const { editor } = makeHistoryEditor(makeFiveClipDoc());
  const et = editor.expandedTimeline;
  et.active = true;
  et.controlBar.clientWidth = 1004;
  editor.setSelectedIds(['b2', 'b3']);
  et._renderControlBar(editor.state, 1, editor.state.boxes[1]);

  // Primary controls stay visible; secondary inline buttons hide; More trigger shows
  assert.equal(et._ctxEditBtn.hidden, false);
  assert.equal(et._ctxAddVidBtn.hidden, false);
  assert.equal(et._ctxDeselBtn.hidden, false);
  assert.equal(et._ctxAddClipBtn.hidden, false);
  assert.equal(et._ctxMoreBtn.hidden, false);
  assert.equal(et._ctxCopyAttrsBtn.hidden, true);
  assert.equal(et._ctxPasteAttrsBtn.hidden, true);
  assert.equal(et._ctxRenderSelBtn.hidden, true);
  assert.equal(et._ctxDupBtn.hidden, true);
  assert.equal(et._ctxDelBtn.hidden, true);

  // Open More menu and verify synchronized labels, disabled state, tooltips, and data-action
  et._openCtxMoreMenu();
  const pop = et._activePopover?.el;
  assert.ok(pop);
  const items = findAll(pop, (n) => n.tagName === 'BUTTON' && n.getAttribute('role') === 'menuitem');
  assert.deepEqual(items.map((b) => b.dataset.action), ['copy-attributes', 'paste-attributes', 'render-selected', 'toggle-disable', 'duplicate', 'delete']);
  assert.equal(items[1].disabled, true);
  assert.equal(items[1].title, et._ctxPasteAttrsBtn.title);
  assert.equal(items[3].textContent, 'Disable (2)');
  assert.equal(items[4].textContent, 'Duplicate (2)');
  assert.equal(items[5].textContent, 'Delete (2)');

  // State change while menu is open stays synchronized
  editor.copyAttributes();
  et._renderControlBar(editor.state, 1, editor.state.boxes[1]);
  assert.equal(items[1].disabled, false);

  // At 1260px and 1320px (<= COMPACT_BAR_WIDTH), compact mode stays active
  for (const w of [1260, 1320]) {
    et.controlBar.clientWidth = w;
    et._renderControlBar(editor.state, 1, editor.state.boxes[1]);
    assert.equal(et.controlBar.classList.contains('is-compact'), true, `clientWidth=${w} should stay compact`);
    assert.equal(et._ctxMoreBtn.hidden, false, `clientWidth=${w} should keep More visible`);
  }

  // Widening above 1320px restores inline buttons, hides More, closes overflow menu,
  // and moves focus from the closed menu to a visible inline control instead of dropping it.
  assert.equal(pop.contains(document.activeElement), true);
  et.controlBar.clientWidth = 1360;
  et._renderControlBar(editor.state, 1, editor.state.boxes[1]);
  assert.equal(et._ctxMoreBtn.hidden, true);
  assert.equal(et._ctxMoreBtn.getAttribute('aria-expanded'), 'false');
  assert.equal(et._ctxCopyAttrsBtn.hidden, false);
  assert.equal(et._ctxPasteAttrsBtn.hidden, false);
  assert.equal(et._ctxRenderSelBtn.hidden, false);
  assert.equal(et._ctxDupBtn.hidden, false);
  assert.equal(et._ctxDelBtn.hidden, false);
  assert.equal(et._activePopover, null);
  assert.equal(document.activeElement, et._ctxCopyAttrsBtn);
});

test('expanded timeline _renderControlBar() migrates focus across compact/wide and deselect transitions when More popover is closed', () => {
  const { editor } = makeHistoryEditor(makeFiveClipDoc());
  const et = editor.expandedTimeline;
  et.active = true;
  editor.setSelectedIds(['b2', 'b3']);

  // 1. Compact with closed popover, focus on More -> widen past 1320px -> moves focus to Copy Attrs
  et.controlBar.clientWidth = 1200;
  et._renderControlBar(editor.state, 1, editor.state.boxes[1]);
  assert.equal(et._ctxMoreBtn.hidden, false);
  assert.equal(et._activePopover, null);
  et._ctxMoreBtn.focus();
  assert.equal(document.activeElement, et._ctxMoreBtn);

  et.controlBar.clientWidth = 1360;
  et._renderControlBar(editor.state, 1, editor.state.boxes[1]);
  assert.equal(et._ctxMoreBtn.hidden, true);
  assert.equal(document.activeElement, et._ctxCopyAttrsBtn);

  // 2. Wide with closed popover, focus on an inline secondary button -> narrow at/below 1320px -> moves focus to More
  et._ctxDupBtn.focus();
  assert.equal(document.activeElement, et._ctxDupBtn);
  et.controlBar.clientWidth = 1260;
  et._renderControlBar(editor.state, 1, editor.state.boxes[1]);
  assert.equal(et._ctxDupBtn.hidden, true);
  assert.equal(et._ctxMoreBtn.hidden, false);
  assert.equal(document.activeElement, et._ctxMoreBtn);

  // 3. Compact with closed popover, focus on More -> deselect -> moves focus to + Clip
  et._renderControlBar(editor.state, null, null);
  assert.equal(et._ctxMoreBtn.hidden, true);
  assert.equal(document.activeElement, et._ctxAddClipBtn);

  // 4. Wide with closed popover, focus on inline secondary button -> deselect -> moves focus to + Clip
  et.controlBar.clientWidth = 1360;
  et._renderControlBar(editor.state, 1, editor.state.boxes[1]);
  et._ctxDelBtn.focus();
  assert.equal(document.activeElement, et._ctxDelBtn);
  et._renderControlBar(editor.state, null, null);
  assert.equal(et._ctxDelBtn.hidden, true);
  assert.equal(document.activeElement, et._ctxAddClipBtn);

  // 5. Overflow fallback: even above 1320px, scrollWidth > clientWidth triggers compact mode and migrates focus to More
  et.controlBar.clientWidth = 1360;
  et.controlBar.scrollWidth = 1360;
  et._renderControlBar(editor.state, 1, editor.state.boxes[1]);
  assert.equal(et.controlBar.classList.contains('is-compact'), false);
  et._ctxDupBtn.focus();
  assert.equal(document.activeElement, et._ctxDupBtn);
  et.controlBar.scrollWidth = 1410;
  et._renderControlBar(editor.state, 1, editor.state.boxes[1]);
  assert.equal(et.controlBar.classList.contains('is-compact'), true);
  assert.equal(et._ctxDupBtn.hidden, true);
  assert.equal(et._ctxMoreBtn.hidden, false);
  assert.equal(document.activeElement, et._ctxMoreBtn);
});

test('expanded timeline overflow-fallback caches hysteresis floor, ignores no-selection overflow, and preserves _ctxMoreBtn focus across resizes and re-renders', () => {
  const { editor } = makeHistoryEditor(makeFiveClipDoc());
  const et = editor.expandedTimeline;
  et.active = true;
  editor.select(1);

  // Without selection, scrollWidth > clientWidth must not flip _lastCompactBar = true
  et.controlBar.clientWidth = 1360;
  et.controlBar.scrollWidth = 1410;
  et._renderControlBar(editor.state, null, null);
  assert.equal(et._lastCompactBar, false);
  assert.equal(et.controlBar.classList.contains('is-compact'), false);
  assert.equal(et._compactOverflowWidth, 0);

  // With selection, overflow fallback collapses and caches hysteresis floor (1410 + 16 = 1426)
  et._renderControlBar(editor.state, 1, editor.state.boxes[1]);
  assert.equal(et._lastCompactBar, true);
  assert.equal(et.controlBar.classList.contains('is-compact'), true);
  assert.equal(et._compactOverflowWidth, 1426);
  assert.equal(et._ctxMoreBtn.hidden, false);

  // Focus More and simulate real-browser blur if hidden is toggled true
  et._ctxMoreBtn.focus();
  assert.equal(document.activeElement, et._ctxMoreBtn);
  let hiddenTrueCount = 0;
  let moreHidden = et._ctxMoreBtn.hidden;
  Object.defineProperty(et._ctxMoreBtn, 'hidden', {
    configurable: true,
    get() { return moreHidden; },
    set(v) {
      moreHidden = Boolean(v);
      if (moreHidden) {
        hiddenTrueCount += 1;
        if (document.activeElement === et._ctxMoreBtn) document.activeElement = document.body;
      }
    },
  });

  // Repeated onViewportResize() within hysteresis floor must not re-render control bar or drop focus
  let renderBarCalls = 0;
  const origRenderBar = et._renderControlBar.bind(et);
  et._renderControlBar = (...args) => {
    renderBarCalls += 1;
    return origRenderBar(...args);
  };
  for (const w of [1360, 1380, 1410, 1426]) {
    et.controlBar.clientWidth = w;
    et.onViewportResize();
    assert.equal(et.controlBar.classList.contains('is-compact'), true);
    assert.equal(document.activeElement, et._ctxMoreBtn);
  }
  assert.equal(renderBarCalls, 0);
  assert.equal(hiddenTrueCount, 0);

  // Direct re-render with unchanged clip/takes also stays in compact mode without hiding More or losing focus
  et.controlBar.clientWidth = 1360;
  origRenderBar(editor.state, 1, editor.state.boxes[1]);
  assert.equal(hiddenTrueCount, 0);
  assert.equal(document.activeElement, et._ctxMoreBtn);

  // Switching to another clip that still overflows clears the cached floor, toggles hidden before scrollWidth flush,
  // and restores focus back to _ctxMoreBtn after re-collapsing
  et.controlBar.clientWidth = 1360;
  et.controlBar.scrollWidth = 1405;
  origRenderBar(editor.state, 0, editor.state.boxes[0]);
  assert.equal(hiddenTrueCount, 1);
  assert.equal(et._compactOverflowWidth, 1421);
  assert.equal(et._ctxMoreBtn.hidden, false);
  assert.equal(document.activeElement, et._ctxMoreBtn);

  // Widening past the hysteresis floor (1422 > 1421) clears the floor, expands inline buttons, and migrates focus
  et.controlBar.clientWidth = 1430;
  et.controlBar.scrollWidth = 1430;
  et.onViewportResize();
  assert.equal(renderBarCalls, 1);
  assert.equal(et._compactOverflowWidth, 0);
  assert.equal(et.controlBar.classList.contains('is-compact'), false);
  assert.equal(et._ctxMoreBtn.hidden, true);
  assert.equal(document.activeElement, et._ctxCopyAttrsBtn);
});

test('expanded timeline raises compact-bar threshold when the Takes stepper is visible so 1340px collapses cleanly', () => {
  const { editor } = makeHistoryEditor(makeFiveClipDoc());
  const et = editor.expandedTimeline;
  et.active = true;
  editor.takes = {
    list: {
      box: 'b2',
      found: {
        ok: true,
        box: {
          in_use: { seed: 101, created: '2026-01-01T00:00:00Z' },
          takes: [{ folder: 't2', seed: 202, usable: true }],
          warnings: [],
        },
      },
    },
  };

  // At 1340px bar width (above 1320px base threshold, below 1400px takes threshold) with Takes stepper visible, secondary actions collapse into More
  et.controlBar.clientWidth = 1340;
  et._renderControlBar(editor.state, 1, editor.state.boxes[1]);
  assert.equal(et._ctxTakeGroup.hidden, false);
  assert.equal(et._ctxMoreBtn.hidden, false);
  assert.equal(et._ctxCopyAttrsBtn.hidden, true);
  assert.equal(et._ctxDelBtn.hidden, true);

  // Widening to 1420px bar width (~1440px viewport) keeps Takes stepper and inline secondary actions visible
  et.controlBar.clientWidth = 1420;
  et._renderControlBar(editor.state, 1, editor.state.boxes[1]);
  assert.equal(et._ctxTakeGroup.hidden, false);
  assert.equal(et._ctxMoreBtn.hidden, true);
  assert.equal(et._ctxCopyAttrsBtn.hidden, false);
  assert.equal(et._ctxDelBtn.hidden, false);

  // At 1340px bar width, switching to a clip without takes expands inline buttons and migrates focus from More
  et.controlBar.clientWidth = 1340;
  et._renderControlBar(editor.state, 1, editor.state.boxes[1]);
  et._ctxMoreBtn.focus();
  assert.equal(document.activeElement, et._ctxMoreBtn);
  et._renderControlBar(editor.state, 0, editor.state.boxes[0]);
  assert.equal(et._ctxTakeGroup.hidden, true);
  assert.equal(et._ctxMoreBtn.hidden, true);
  assert.equal(et._ctxCopyAttrsBtn.hidden, false);
  assert.equal(document.activeElement, et._ctxCopyAttrsBtn);
});

test('expanded timeline More menu handles aria-expanded, toggle click, ArrowDown/ArrowUp/Escape, outside click, right align, and Render Selected focus', () => {
  const { editor } = makeHistoryEditor(makeFiveClipDoc());
  const et = editor.expandedTimeline;
  et.active = true;
  et.controlBar.clientWidth = 1004;
  editor.setSelectedIds(['b2', 'b3']);
  et._renderControlBar(editor.state, 1, editor.state.boxes[1]);

  // Initial aria-expanded is false
  assert.equal(et._ctxMoreBtn.getAttribute('aria-expanded'), 'false');

  // Right-aligned popover positioning uses rAnchor.right - rRoot.left - popW
  et.root.getBoundingClientRect = () => ({ left: 20, top: 10, right: 1024, bottom: 710, width: 1004, height: 700 });
  et._ctxMoreBtn.getBoundingClientRect = () => ({ left: 760, top: 40, right: 824, bottom: 64, width: 64, height: 24 });
  const probePop = document.createElement('div');
  probePop.getBoundingClientRect = () => ({ left: 0, top: 0, right: 180, bottom: 160, width: 180, height: 160 });
  et._positionPopover(probePop, et._ctxMoreBtn, { align: 'right' });
  // (824 - 20) - 180 = 624px
  assert.equal(probePop.style.left, '624px');

  // Toggle click opens and closes menu while syncing aria-expanded and keeping focus on More
  et._ctxMoreBtn.dispatchEvent({ type: 'click', stopPropagation() {} });
  assert.ok(et._activePopover?.el);
  assert.equal(et._ctxMoreBtn.getAttribute('aria-expanded'), 'true');
  assert.equal(document.activeElement?.dataset?.action, 'copy-attributes');

  et._ctxMoreBtn.dispatchEvent({ type: 'click', stopPropagation() {} });
  assert.equal(et._activePopover, null);
  assert.equal(et._ctxMoreBtn.getAttribute('aria-expanded'), 'false');
  assert.equal(document.activeElement, et._ctxMoreBtn);

  // ArrowDown on More opens menu and focuses first enabled item; Escape closes and restores focus to More
  let arrowDownPrevented = false;
  et._ctxMoreBtn.dispatchEvent({
    type: 'keydown',
    key: 'ArrowDown',
    preventDefault() { arrowDownPrevented = true; },
    stopPropagation() {},
  });
  assert.equal(arrowDownPrevented, true);
  assert.equal(et._ctxMoreBtn.getAttribute('aria-expanded'), 'true');
  const firstMenu = et._activePopover?.el;
  assert.ok(firstMenu);
  assert.equal(document.activeElement?.dataset?.action, 'copy-attributes');

  firstMenu.dispatchEvent({
    type: 'keydown',
    key: 'Escape',
    preventDefault() {},
    stopPropagation() {},
  });
  assert.equal(et._activePopover, null);
  assert.equal(et._ctxMoreBtn.getAttribute('aria-expanded'), 'false');
  assert.equal(document.activeElement, et._ctxMoreBtn);

  // ArrowUp on More opens menu and focuses last enabled item (Delete (2))
  let arrowUpPrevented = false;
  et._ctxMoreBtn.dispatchEvent({
    type: 'keydown',
    key: 'ArrowUp',
    preventDefault() { arrowUpPrevented = true; },
    stopPropagation() {},
  });
  assert.equal(arrowUpPrevented, true);
  assert.equal(et._ctxMoreBtn.getAttribute('aria-expanded'), 'true');
  assert.equal(document.activeElement?.dataset?.action, 'delete');

  // Outside click closes menu without stealing focus back to More
  const externalBtn = document.createElement('button');
  document.body.append(externalBtn);
  externalBtn.focus();
  et._onDocClick({ target: externalBtn });
  assert.equal(et._activePopover, null);
  assert.equal(et._ctxMoreBtn.getAttribute('aria-expanded'), 'false');
  assert.equal(document.activeElement, externalBtn);

  // ArrowUp skips disabled last item (single clip -> Delete disabled -> focuses Duplicate)
  const oneClipDoc = makeFiveClipDoc();
  oneClipDoc.boxes = [oneClipDoc.boxes[0]];
  const { editor: singleEditor } = makeHistoryEditor(oneClipDoc);
  const singleEt = singleEditor.expandedTimeline;
  singleEt.active = true;
  singleEt.controlBar.clientWidth = 1004;
  singleEditor.select(0);
  singleEt._renderControlBar(singleEditor.state, 0, singleEditor.state.boxes[0]);
  assert.equal(singleEt._ctxDelBtn.disabled, true);
  singleEt._ctxMoreBtn.dispatchEvent({
    type: 'keydown',
    key: 'ArrowUp',
    preventDefault() {},
    stopPropagation() {},
  });
  assert.equal(document.activeElement?.dataset?.action, 'duplicate');
  singleEt._closeSubPopover({ restoreFocus: false });

  // Render Selected restores focus to More before queueSelected() and on guarded no-ops
  let activeDuringQueue = null;
  editor.queueSelected = () => { activeDuringQueue = document.activeElement; };
  et._openCtxMoreMenu();
  const renderItem = findAll(et._activePopover.el, (n) => n.dataset?.action === 'render-selected')[0];
  assert.ok(renderItem);
  renderItem.dispatchEvent({ type: 'click', stopPropagation() {} });
  assert.equal(et._activePopover, null);
  assert.equal(activeDuringQueue, et._ctxMoreBtn);
  assert.equal(document.activeElement, et._ctxMoreBtn);

  // Guarded no-op (promptDraftsReady === false) still restores focus to More instead of dropping it
  let queueCalled = false;
  editor.queueSelected = () => { queueCalled = true; };
  et._openCtxMoreMenu();
  const guardedRenderItem = findAll(et._activePopover.el, (n) => n.dataset?.action === 'render-selected')[0];
  editor.promptDraftsReady = () => false;
  guardedRenderItem.dispatchEvent({ type: 'click', stopPropagation() {} });
  assert.equal(queueCalled, false);
  assert.equal(et._activePopover, null);
  assert.equal(document.activeElement, et._ctxMoreBtn);
});

test('openPasteAttributesDialog traps Tab focus, marks siblings inert, stops keydown propagation, and blocks Studio.key() leaks', async () => {
  const { editor } = makeHistoryEditor(makeFiveClipDoc());
  const bgSibling = document.createElement('div');
  const openerBtn = document.createElement('button');
  bgSibling.append(openerBtn);
  document.body.append(bgSibling);
  openerBtn.focus();

  const clipboard = extractClipAttributes(editor.state, 1);
  const dialogPromise = openPasteAttributesDialog({
    clipboard,
    targetCount: 2,
    mount: document.body,
    opener: openerBtn,
  });

  const dialog = findAll(document.body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3cb-paste-dialog'))[0];
  assert.ok(dialog);
  assert.equal(dialog.getAttribute('aria-modal'), 'true');
  assert.equal(bgSibling.inert, true);
  assert.equal(getActiveModalLayers().some((layer) => layer.getContainer?.() === dialog), true);

  // Tab wraps from last focusable (Paste Attributes button) back to first focusable (Close button),
  // and Shift+Tab wraps from first back to last.
  const closeBtn = findAll(dialog, (n) => n.tagName === 'BUTTON' && n.classList.contains('h3cb-paste-close'))[0];
  const pasteBtn = findAll(dialog, (n) => n.tagName === 'BUTTON' && n.classList.contains('h3ct-primary'))[0];
  assert.equal(document.activeElement, pasteBtn);

  let tabPrevented = false;
  dialog.dispatchEvent({
    type: 'keydown',
    key: 'Tab',
    shiftKey: false,
    target: pasteBtn,
    bubbles: true,
    preventDefault() { tabPrevented = true; },
    stopPropagation() {},
  });
  assert.equal(tabPrevented, true);
  assert.equal(document.activeElement, closeBtn);

  let shiftTabPrevented = false;
  dialog.dispatchEvent({
    type: 'keydown',
    key: 'Tab',
    shiftKey: true,
    target: closeBtn,
    bubbles: true,
    preventDefault() { shiftTabPrevented = true; },
    stopPropagation() {},
  });
  assert.equal(shiftTabPrevented, true);
  assert.equal(document.activeElement, pasteBtn);

  // Non-Escape keydown inside dialog stops propagation.
  for (const keyEvt of [
    { key: ' ', code: 'Space' },
    { key: 'j', code: 'KeyJ' },
    { key: 'k', code: 'KeyK' },
    { key: 'l', code: 'KeyL' },
    { key: 'Delete', code: 'Delete' },
    { key: 'v', code: 'KeyV', ctrlKey: true, shiftKey: true },
  ]) {
    let stopped = false;
    dialog.dispatchEvent({
      type: 'keydown',
      ...keyEvt,
      target: pasteBtn,
      bubbles: false,
      preventDefault() {},
      stopPropagation() { stopped = true; },
    });
    assert.equal(stopped, true, `expected dialog keydown to stopPropagation for ${keyEvt.key}`);
  }

  // Studio.key() must not leak Space, J/K/L, Delete, or Ctrl/Cmd+Shift+V while Paste Attributes is open.
  const leaked = [];
  const fakeStudio = Object.create(Studio.prototype);
  fakeStudio.root = bgSibling;
  fakeStudio.focusManager = null;
  fakeStudio.host = {
    editor: {
      pasteAttributes: () => leaked.push('pasteAttributes'),
      copyAttributes: () => leaked.push('copyAttributes'),
      remove: () => leaked.push('remove'),
      clearRange: () => leaked.push('clearRange'),
    },
  };
  fakeStudio.togglePlayback = () => leaked.push('togglePlayback');
  fakeStudio.shuttlePlayback = (dir) => leaked.push(`shuttle:${dir}`);
  fakeStudio.toggleShortcutsDialog = () => leaked.push('shortcuts');
  fakeStudio.close = () => leaked.push('close');

  for (const keyEvt of [
    { key: ' ', code: 'Space' },
    { key: 'j', code: 'KeyJ' },
    { key: 'k', code: 'KeyK' },
    { key: 'l', code: 'KeyL' },
    { key: 'Delete', code: 'Delete' },
    { key: 'v', code: 'KeyV', ctrlKey: true, shiftKey: true },
  ]) {
    let stopped = false;
    fakeStudio.key({
      ...keyEvt,
      target: bgSibling,
      preventDefault() {},
      stopPropagation() { stopped = true; },
    });
    assert.equal(stopped, true, `expected Studio.key() to stopPropagation for ${keyEvt.key} while Paste Attributes is open`);
  }
  assert.deepEqual(leaked, []);

  // Closing via Escape deactivates focus trap, clears inert, and restores opener focus.
  dialog.dispatchEvent({
    type: 'keydown',
    key: 'Escape',
    target: pasteBtn,
    bubbles: true,
    preventDefault() {},
    stopPropagation() {},
  });
  const result = await dialogPromise;
  assert.equal(result.action, 'cancel');
  assert.equal(bgSibling.inert, false);
  assert.equal(getActiveModalLayers().some((layer) => layer.getContainer?.() === dialog), false);
  assert.equal(document.activeElement, openerBtn);
});

test('bulk inspector uses FLF_REFMODS_COPY.label consistently across ATTRIBUTE_GROUPS, aria-label, and checkbox label', () => {
  const { editor } = makeHistoryEditor(makeFiveClipDoc());
  const flfGroup = ATTRIBUTE_GROUPS.find((g) => g.id === 'flf_refmods');
  assert.ok(flfGroup);
  assert.equal(flfGroup.label, FLF_REFMODS_COPY.label);
  assert.equal(editor.bulkInspector.flfInput.getAttribute('aria-label'), FLF_REFMODS_COPY.label);
  const labelText = findAll(editor.bulkInspector.flfInput.parentNode, (n) => n.tagName === 'SPAN')
    .map((n) => n.textContent)
    .join(' ');
  assert.equal(labelText, FLF_REFMODS_COPY.label);
  assert.equal(labelText.includes('FLF2VA'), false);
});

test('copyAttributes and pasteAttributes emit Studio toasts and announcer messages in single-clip and Expanded Timeline modes', async () => {
  const doc = {
    version: 1,
    prompt: '',
    boxes: [
      { id: 'b1', frames: 73, cut: true, prompt: 'Clip 1', seed: 101, memory: 'off' },
      { id: 'b2', frames: 102, cut: false, prompt: 'Clip 2', seed: 202, memory: 'scene', seed_mode: 'randomize' },
      { id: 'b3', frames: 90, cut: true, imported: true, imported_frames: 90, prompt: 'Imported clip', seed: 303, memory: 'off' },
    ],
  };

  const statusCalls = [];
  const undoCalls = [];
  const announced = [];
  const { editor } = makeHistoryEditor(doc, {
    showStatusToast: (message, options = {}) => {
      statusCalls.push({ message, options });
      studio.showStatusToast(message, options);
    },
    hideStatusToast: () => {
      studio.hideStatusToast();
    },
    showUndoToast: (message, options = {}) => {
      undoCalls.push({ message, options });
      studio.showUndoToast(message, options);
    },
    undo: () => {
      undoTriggered += 1;
    },
  });
  let undoTriggered = 0;
  // Save and set up minimal Studio DOM stubs needed for toast & announcer verification
  const savedGlobals = {
    docAdd: document.addEventListener,
    docRemove: document.removeEventListener,
    window: globalThis.window,
    innerWidth: globalThis.innerWidth,
    innerHeight: globalThis.innerHeight,
    addEventListener: globalThis.addEventListener,
    removeEventListener: globalThis.removeEventListener,
    matchMedia: globalThis.matchMedia,
    MutationObserver: globalThis.MutationObserver,
    localStorage: globalThis.localStorage,
  };
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  globalThis.window ??= globalThis;
  globalThis.innerWidth ??= 1440;
  globalThis.innerHeight ??= 900;
  globalThis.addEventListener ??= () => {};
  globalThis.removeEventListener ??= () => {};
  globalThis.matchMedia ??= () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
  globalThis.localStorage ??= { getItem: () => null, setItem() {} };
  const studio = new Studio();
  studio.announcer = {
    announce(msg, opts) { announced.push({ msg, opts }); },
  };
  document.body.append(studio.root);

  try {
    // Seed an active/paused job in studio.activity to verify transient toasts never clobber it
    studio.showActivity({ text: 'Generating still batch…', onStop: () => {} });
    studio._stillBatchActivity = true;
    studio.stillBatchRetryBtn.hidden = false;
    assert.equal(studio.activityStopBtn.hidden, false);

    // 1. Empty clipboard paste emits polite statusToast instead of failing silently or clobbering studio.activity
    editor.select(0);
    const emptyResult = await editor.pasteAttributes();
    assert.equal(emptyResult, false);
    assert.equal(statusCalls.length, 1);
    assert.match(statusCalls[0].message, /Copy attributes from a clip first/i);
    assert.equal(studio.statusToast.hidden, false);
    assert.equal(studio.statusToast.classList.contains('is-error'), false);
    assert.equal(announced.at(-1)?.opts?.politeness, 'polite');
    assert.equal(studio._stillBatchActivity, true, 'Transient status toast must not clear _stillBatchActivity');
    assert.equal(studio.writerMessage.textContent, 'Generating still batch…');
    assert.equal(studio.activityStopBtn.hidden, false);
    assert.equal(studio.stillBatchRetryBtn.hidden, false);

    // 2. Copy Attributes in single-clip mode updates bulkInspector AND emits Studio statusToast + announcer
    assert.equal(editor.bulkInspector.root.hidden, true);
    editor.select(1);
    editor.copyAttributes();
    assert.equal(statusCalls.at(-1)?.message, 'Copied attributes from Clip 2.');
    assert.equal(editor.bulkInspector.noticeEl.textContent, 'Copied attributes from Clip 2.');
    assert.equal(studio.statusToastText.textContent, 'Copied attributes from Clip 2.');
    assert.equal(announced.at(-1)?.msg, 'Copied attributes from Clip 2.');
    assert.equal(announced.at(-1)?.opts?.politeness, 'polite');
    assert.equal(studio.writerMessage.textContent, 'Generating still batch…');

    // 3. Paste Attributes in single-clip mode emits Undo toast + announcer
    editor.select(0);
    const singleChanged = await editor.pasteAttributes({ groups: ['memory', 'seed_mode'], skipDialog: true });
    assert.equal(singleChanged, true);
    assert.equal(undoCalls.at(-1)?.message, 'Pasted attributes onto 1 clip.');
    assert.equal(studio.undoToast.hidden, false);
    assert.equal(studio.undoToastText.textContent, 'Pasted attributes onto 1 clip.');
    assert.equal(announced.at(-1)?.msg, 'Pasted attributes onto 1 clip.');
    assert.equal(announced.at(-1)?.opts?.politeness, 'polite');

    // 3b. No-op paste (already identical attributes) emits polite "No attributes changed." toast
    const noopChanged = await editor.pasteAttributes({ groups: ['memory', 'seed_mode'], skipDialog: true });
    assert.equal(noopChanged, false);
    assert.equal(statusCalls.at(-1)?.message, 'No attributes changed.');
    assert.equal(studio.statusToast.hidden, false);
    assert.equal(studio.statusToast.classList.contains('is-error'), false);
    assert.equal(studio.statusToastText.textContent, 'No attributes changed.');

    // 4. Paste Attributes in Expanded Timeline mode with compatibility warning emits sticky error statusToast;
    //    clicking Undo clears both the warning statusToast and BulkInspector.noticeEl while leaving live activity intact.
    editor.expandedTimeline.active = true;
    editor.setSelectedIds(['b1', 'b3']);
    const expandedChanged = await editor.pasteAttributes({ groups: ['length'], skipDialog: true });
    assert.equal(expandedChanged, true);
    assert.equal(undoCalls.at(-1)?.message, 'Pasted attributes onto 2 clips.');
    assert.match(statusCalls.at(-1)?.message ?? '', /Skipped 1 imported clip/i);
    assert.equal(statusCalls.at(-1)?.options?.error, true);
    assert.equal(studio.statusToast.hidden, false);
    assert.equal(studio.statusToast.classList.contains('is-error'), true);
    assert.equal(studio.statusToastDismissBtn.hidden, false);
    assert.match(announced.at(-1)?.msg ?? '', /Skipped 1 imported clip/i);
    assert.match(editor.bulkInspector.noticeEl.textContent, /Skipped 1 imported clip/i);
    assert.equal(studio.activity.classList.contains('is-error'), false, 'Live activity bar is untouched by warning toast');
    assert.equal(studio._stillBatchActivity, true);

    studio.undoToastActionBtn.dispatchEvent({ type: 'click', target: studio.undoToastActionBtn, preventDefault() {}, stopPropagation() {} });
    assert.equal(undoTriggered, 1);
    assert.equal(studio.undoToast.hidden, true);
    assert.equal(studio.statusToast.hidden, true, 'Undo clears paired warning statusToast');
    assert.equal(editor.bulkInspector.noticeEl.hidden, true, 'Undo clears BulkInspector notice');
    assert.equal(editor.bulkInspector.noticeEl.textContent, '');

    // 5. openPasteAttributesDialog returns cancel immediately when mount is null (no detached showModal error)
    const nullMountRes = await openPasteAttributesDialog({
      clipboard: editor.attributeClipboard,
      targetCount: 1,
      mount: null,
    });
    assert.deepEqual(nullMountRes, { action: 'cancel', groups: [] });
  } finally {
    studio.hideActivity();
    studio.hideStatusToast();
    studio.hideUndoToast();
    studio.root.remove?.();
    editor.destroy();
    document.addEventListener = savedGlobals.docAdd;
    document.removeEventListener = savedGlobals.docRemove;
    globalThis.window = savedGlobals.window;
    globalThis.innerWidth = savedGlobals.innerWidth;
    globalThis.innerHeight = savedGlobals.innerHeight;
    globalThis.addEventListener = savedGlobals.addEventListener;
    globalThis.removeEventListener = savedGlobals.removeEventListener;
    globalThis.matchMedia = savedGlobals.matchMedia;
    globalThis.MutationObserver = savedGlobals.MutationObserver;
    globalThis.localStorage = savedGlobals.localStorage;
  }
});

test('bulk inspector labels pooled LoRA controls per row index and aligns Frames accessible name with visible label', () => {
  const { editor } = makeHistoryEditor(makeFiveClipDoc());
  editor.setSelectedIds(['b4', 'b5']);

  // Frames input accessible name must start with its visible label "Frames" (WCAG 2.2 SC 2.5.3).
  const framesVisibleLabel = findAll(editor.bulkInspector.framesInput.parentNode, (n) => n.tagName === 'SPAN')
    .map((n) => n.textContent.trim())
    .join(' ');
  assert.equal(framesVisibleLabel, 'Frames');
  const framesAriaLabel = editor.bulkInspector.framesInput.getAttribute('aria-label') ?? '';
  assert.equal(framesAriaLabel, 'Frames (bulk)');
  assert.equal(framesAriaLabel.startsWith(framesVisibleLabel), true);

  // Add two shared LoRA rows and confirm row-indexed aria-labels on toggle and select (WCAG 2.2 SC 4.1.2).
  editor.bulkInspector.loraAddBtn.click();
  editor.bulkInspector.loraAddBtn.click();
  const toggles = findAll(editor.bulkInspector.loraListEl, (n) => n.classList.contains('h3ct-lora-toggle'));
  const selects = findAll(editor.bulkInspector.loraListEl, (n) => n.classList.contains('h3ct-lora-select'));
  assert.equal(toggles.length, 2);
  assert.equal(selects.length, 2);
  assert.equal(toggles[0].getAttribute('aria-label'), 'Enable shared LoRA 1');
  assert.equal(selects[0].getAttribute('aria-label'), 'Shared LoRA 1 model');
  assert.equal(toggles[1].getAttribute('aria-label'), 'Enable shared LoRA 2');
  assert.equal(selects[1].getAttribute('aria-label'), 'Shared LoRA 2 model');

  // Remove the first LoRA row and confirm pooled row labels refresh to index 1 (no stale index 2).
  const removeBtns = findAll(editor.bulkInspector.loraListEl, (n) => n.tagName === 'BUTTON' && n.textContent === 'Remove');
  assert.equal(removeBtns.length, 2);
  removeBtns[0].click();
  const remainingToggles = findAll(editor.bulkInspector.loraListEl, (n) => n.classList.contains('h3ct-lora-toggle'));
  const remainingSelects = findAll(editor.bulkInspector.loraListEl, (n) => n.classList.contains('h3ct-lora-select'));
  assert.equal(remainingToggles.length, 1);
  assert.equal(remainingSelects.length, 1);
  assert.equal(remainingToggles[0].getAttribute('aria-label'), 'Enable shared LoRA 1');
  assert.equal(remainingSelects[0].getAttribute('aria-label'), 'Shared LoRA 1 model');
});

test('clearing bulk selection moves focus out of hidden bulk panel into single-clip panelEl without stealing external focus', () => {
  const { editor } = makeHistoryEditor(makeFiveClipDoc());
  document.body.append(editor.root);

  // Case 1: Focus on Clear Selection button inside bulk panel -> clicking moves focus into panelEl (active tab).
  editor.setSelectedIds(['b2', 'b3']);
  assert.equal(editor.bulkInspector.root.hidden, false);
  editor.bulkInspector.clearBtn.focus();
  assert.equal(document.activeElement, editor.bulkInspector.clearBtn);

  editor.bulkInspector.clearBtn.click();
  assert.equal(editor.bulkInspector.root.hidden, true);
  assert.equal(editor.bulkInspector.root.contains(document.activeElement), false);
  assert.equal(editor.panelEl.contains(document.activeElement), true);
  assert.equal(document.activeElement, editor.tabButtons[editor.activeTab]);

  // Case 2: When active tab button is disabled, focusSurface still moves focus out of hidden bulk panel into panelEl.
  editor.setSelectedIds(['b2', 'b3']);
  const activeTabBtn = editor.tabButtons[editor.activeTab];
  activeTabBtn.disabled = true;
  editor.bulkInspector.clearBtn.focus();
  editor.bulkInspector.clearBtn.click();
  assert.equal(editor.bulkInspector.root.hidden, true);
  assert.equal(editor.bulkInspector.root.contains(document.activeElement), false);
  assert.equal(editor.panelEl.contains(document.activeElement), true);
  activeTabBtn.disabled = false;

  // Case 3: When focus is outside bulkInspector.root (e.g. clicking a timeline clip), hiding bulk panel does not steal focus.
  editor.setSelectedIds(['b2', 'b3']);
  const outsideBtn = document.createElement('button');
  document.body.append(outsideBtn);
  outsideBtn.focus();
  assert.equal(document.activeElement, outsideBtn);

  editor.select(0);
  assert.equal(editor.bulkInspector.root.hidden, true);
  assert.equal(document.activeElement, outsideBtn);
});

test('applyBulkFrames updates freeze-frame hold duration in place and reconciles multi-track overlaps when growing or shrinking', () => {
  const doc = {
    version: 1,
    prompt: '',
    requires: ['timeline-tracks-1', 'clip-edits-1'],
    tracks: [
      { id: 'v1', type: 'video', name: 'Video 1' },
      { id: 'v2', type: 'video', name: 'Video 2' },
    ],
    boxes: [
      {
        id: 'b1',
        track: 'v1',
        start: 0,
        frames: 24,
        exact: true,
        cut: true,
        prompt: 'freeze hold',
        seed: 1,
        source_box: 'orig1',
        freeze: { source_take: 'take_a', source_frame: 7, frames: 24 },
      },
      { id: 'b2', track: 'v1', start: 24, frames: 73, cut: true, prompt: 'after freeze', seed: 2 },
      { id: 'b3', track: 'v2', start: 0, frames: 73, cut: true, prompt: 'overlay', seed: 3 },
    ],
    overlap_switches: [
      { id: 'sw1', from: 'b1', to: 'b3', at: 20, fade: 2, sound: 'screen' },
    ],
  };
  const { editor, history } = makeHistoryEditor(doc);
  editor.setSelectedIds(['b1', 'b2']);

  // Grow freeze hold from 24 to 48 frames (and b2 snaps to 56 on 17k+5 fresh grid).
  editor.bulkInspector.framesInput.value = '48';
  editor.bulkInspector.framesInput.fire('change');
  assert.deepEqual(editor.state.boxes[0].freeze, { source_take: 'take_a', source_frame: 7, frames: 48 });
  assert.equal(editor.state.boxes[0].source_box, 'orig1');
  assert.equal(editor.state.boxes[1].start, 48); // pushed right to avoid overlap on v1
  assert.equal(editor.state.boxes[1].frames, 56); // fresh 17*3 + 5 = 56

  // Shrink freeze hold to 12 frames -> overlap switch at frame 20 must be clamped inside [0, 12].
  editor.setSelectedIds(['b1', 'b2']);
  editor.bulkInspector.framesInput.value = '12';
  editor.bulkInspector.framesInput.fire('change');
  assert.deepEqual(editor.state.boxes[0].freeze, { source_take: 'take_a', source_frame: 7, frames: 12 });
  assert.ok(editor.state.overlap_switches[0].at < 12);

  // Single Undo restores previous 48-frame freeze state; second Undo restores original 24-frame state.
  assert.equal(history.undo(), true);
  assert.equal(editor.state.boxes[0].freeze.frames, 48);
  assert.equal(history.undo(), true);
  assert.equal(editor.state.boxes[0].freeze.frames, 24);
  assert.equal(editor.state.boxes[1].start, 24);
});

test('applyBulkFrames and applyBulkExact protect non-destructive clip-edits-1 fields and skip freeze on exact toggles', () => {
  const doc = {
    version: 1,
    prompt: '',
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'b1', frames: 73, cut: true, prompt: 'standard', seed: 1 },
      { id: 'b2', frames: 68, cut: false, prompt: 'trimmed', seed: 2, trim_in: 4, trim_out: 60 },
      { id: 'b3', frames: 68, cut: false, prompt: 'pinned video', seed: 3, source_take: 'take_v1' },
      { id: 'b4', frames: 68, cut: false, prompt: 'pinned audio', seed: 4, audio_source_take: 'take_a1' },
      { id: 'b5', frames: 68, cut: false, prompt: 'split child', seed: 5, source_box: 'b1' },
      { id: 'b6', frames: 24, exact: true, cut: true, prompt: 'freeze', seed: 6, source_box: 'b1', freeze: { source_take: 'take_f', source_frame: 3, frames: 24 } },
    ],
  };
  const { editor, history } = makeHistoryEditor(doc);
  editor.setSelectedIds(['b1', 'b2', 'b3', 'b4', 'b5', 'b6']);

  // Selection hint reports protected clips and freeze clip.
  assert.equal(editor.bulkInspector.importedHint.hidden, false);
  assert.match(editor.bulkInspector.importedHint.textContent, /4 trimmed\/retimed\/take-pinned clips/);
  assert.match(editor.bulkInspector.importedHint.textContent, /1 freeze-frame clip/);

  // Bulk frame edit updates b1 (standard) and b6 (freeze.frames), while preserving b2-b5 intact.
  editor.bulkInspector.framesInput.value = '100';
  editor.bulkInspector.framesInput.fire('change');
  assert.equal(editor.state.boxes[0].frames, 107); // fresh 17*6 + 5
  assert.equal(editor.state.boxes[1].frames, 68);
  assert.equal(editor.state.boxes[1].trim_in, 4);
  assert.equal(editor.state.boxes[1].trim_out, 60);
  assert.equal(editor.state.boxes[2].frames, 68);
  assert.equal(editor.state.boxes[2].source_take, 'take_v1');
  assert.equal(editor.state.boxes[3].frames, 68);
  assert.equal(editor.state.boxes[3].audio_source_take, 'take_a1');
  assert.equal(editor.state.boxes[4].frames, 68);
  assert.equal(editor.state.boxes[4].source_box, 'b1');
  assert.deepEqual(editor.state.boxes[5].freeze, { source_take: 'take_f', source_frame: 3, frames: 100 });
  assert.match(editor.bulkInspector.noticeEl.textContent, /Skipped 4 trimmed\/retimed\/take-pinned clips/);

  // Bulk exact edit updates b1 only, skipping freeze b6 and protected b2-b5.
  editor.bulkInspector.exactInput.checked = true;
  editor.bulkInspector.exactInput.fire('change');
  assert.equal(Boolean(editor.state.boxes[0].exact), true);
  assert.equal(Boolean(editor.state.boxes[1].exact), false);
  assert.equal(editor.state.boxes[1].trim_in, 4);
  assert.equal(editor.state.boxes[2].source_take, 'take_v1');
  assert.equal(editor.state.boxes[3].audio_source_take, 'take_a1');
  assert.equal(editor.state.boxes[4].source_box, 'b1');
  assert.deepEqual(editor.state.boxes[5].freeze, { source_take: 'take_f', source_frame: 3, frames: 100 });
  assert.match(editor.bulkInspector.noticeEl.textContent, /Skipped 1 freeze-frame clip/);
  assert.match(editor.bulkInspector.noticeEl.textContent, /Skipped 4 trimmed\/retimed\/take-pinned clips/);

  // Undo restores both steps cleanly.
  assert.equal(history.undo(), true);
  assert.equal(Boolean(editor.state.boxes[0].exact), false);
  assert.equal(history.undo(), true);
  assert.equal(editor.state.boxes[0].frames, 73);
  assert.equal(editor.state.boxes[5].freeze.frames, 24);
});

test('applyBulkMutation gates commit and undoStep strictly on serialized state diff', () => {
  const { editor, history, calls } = makeHistoryEditor(makeFiveClipDoc());
  editor.setSelectedIds(['b2', 'b3']);
  const initialIndex = history.index;
  const initialWrites = calls.writes;
  const initialUndoSteps = calls.undoStep;

  // No-op mutator returning true must NOT commit or add an undo entry.
  const noOpResult = editor.applyBulkMutation(() => true);
  assert.equal(noOpResult, false);
  assert.equal(history.index, initialIndex);
  assert.equal(calls.writes, initialWrites);
  assert.equal(calls.undoStep, initialUndoSteps);

  // Real mutation returning false MUST still commit and create exactly one undo entry.
  const beforeSerialized = model.serialize(editor.state);
  const mutatedResult = editor.applyBulkMutation((indices) => {
    editor.state.boxes[indices[0]].memory = 'scene_tail';
    return false;
  });
  assert.equal(mutatedResult, true);
  assert.equal(history.index, initialIndex + 1);
  assert.equal(calls.writes, initialWrites + 1);
  assert.equal(editor.state.boxes[1].memory, 'scene_tail');

  // Single Undo restores exact pre-edit state.
  assert.equal(history.undo(), true);
  assert.equal(model.serialize(editor.state), beforeSerialized);
  assert.equal(editor.state.boxes[1].memory, 'scene');
});

test('applyPasteAttributes applies join before length so pasting fresh 362-frame cut onto continuing clip preserves 362 frames', async () => {
  const doc = {
    version: 1,
    prompt: '',
    boxes: [
      { id: 'b1', frames: 362, cut: true, prompt: 'fresh max', seed: 1 },
      { id: 'b2', frames: 68, cut: false, prompt: 'continuing', seed: 2 },
    ],
  };
  const { editor, history } = makeHistoryEditor(doc);

  // Copy from fresh cut clip b1 (362 frames) and paste join + length onto continuing clip b2.
  editor.select(0);
  editor.copyAttributes();
  editor.setSelectedIds(['b2']);
  const changed = await editor.pasteAttributes({ groups: ['length', 'join'], skipDialog: true });
  assert.equal(changed, true);
  assert.equal(editor.state.boxes[1].cut, true);
  assert.equal(editor.state.boxes[1].frames, 362); // NOT clamped to 362 - 22 = 340!

  // Single Undo restores b2 to continuing 68 frames.
  assert.equal(history.undo(), true);
  assert.equal(editor.state.boxes[1].cut, false);
  assert.equal(editor.state.boxes[1].frames, 68);
});

test('multi-track summarizeBulkSelection and applyBulkJoin skip every track-start clip and check track predecessor for continueAfterStack', () => {
  // Interleaved array order across Video 1 and Video 2:
  // idx 0: v1_a (v1 start 0..73, stacked with layer)
  // idx 1: v2_a (v2 start 0..73, NOT stacked) -- track-start clip on v2!
  // idx 2: v1_b (v1 start 73..146, cut: true) -- predecessor on v1 is idx 0 (stacked), NOT idx 1!
  // idx 3: v2_b (v2 start 73..146, cut: true) -- predecessor on v2 is idx 1 (not stacked), NOT idx 2!
  const doc = {
    version: 1,
    prompt: '',
    requires: ['timeline-tracks-1', 'video-layers-1'],
    tracks: [
      { id: 'v1', type: 'video', name: 'Video 1' },
      { id: 'v2', type: 'video', name: 'Video 2' },
    ],
    boxes: [
      {
        id: 'v1_a',
        track: 'v1',
        start: 0,
        frames: 73,
        cut: true,
        prompt: 'v1 stacked',
        seed: 1,
        layers: [{ id: 'l1', prompt: 'alt', seed: 11 }],
        switch: { cuts: [{ at: 24, to: 'l1' }], fade: 0, sound: 'screen' },
      },
      { id: 'v2_a', track: 'v2', start: 0, frames: 73, cut: true, prompt: 'v2 start', seed: 2 },
      { id: 'v1_b', track: 'v1', start: 73, frames: 73, cut: true, prompt: 'v1 second', seed: 3 },
      { id: 'v2_b', track: 'v2', start: 73, frames: 73, cut: true, prompt: 'v2 second', seed: 4 },
    ],
  };

  const { editor } = makeHistoryEditor(doc);
  const summary = summarizeBulkSelection(editor.state, [0, 1, 2, 3]);
  assert.deepEqual(summary.joinEligible, [2, 3]);
  assert.equal(summary.trackStartCount, 2);
  assert.equal(summary.includesFirstClip, true);

  editor.setSelectedIds(['v1_a', 'v2_a', 'v1_b', 'v2_b']);
  assert.equal(editor.bulkInspector.firstClipHint.hidden, false);
  assert.match(editor.bulkInspector.firstClipHint.textContent, /2 track-start clips/);

  editor.bulkInspector.joinSelect.value = 'continue';
  editor.bulkInspector.joinSelect.fire('change');

  // Track starts v1_a (idx 0) and v2_a (idx 1) stay Cut.
  assert.equal(editor.state.boxes[0].cut, true);
  assert.equal(editor.state.boxes[1].cut, true);
  // v1_b (idx 2) is blocked because its v1 predecessor v1_a (idx 0) is a multi-video stack!
  assert.equal(editor.state.boxes[2].cut, true);
  // v2_b (idx 3) is allowed to Continue because its v2 predecessor v2_a (idx 1) is NOT stacked!
  assert.equal(editor.state.boxes[3].cut, false);
  assert.match(editor.bulkInspector.noticeEl.textContent, /Skipped 2 track-start clips/);
  assert.match(editor.bulkInspector.noticeEl.textContent, /multi-video stack/);
});

test('TimelineEditor.addVideo switches the true track follower on interleaved and out-of-order multi-track boxes', () => {
  // Case A: Interleaved boxes [v1_a (0..73), v2_a (0..73, continue/cut), v1_b (73..141, cut: false)]
  // Selecting v1_a (idx 0) and calling addVideo() must flip v1_b (idx 2), NOT v2_a (idx 1), and announce clip 3.
  const interleavedToasts = [];
  const interleavedDoc = {
    version: 1,
    prompt: '',
    requires: ['timeline-tracks-1'],
    tracks: [
      { id: 'v1', type: 'video', name: 'Video 1' },
      { id: 'v2', type: 'video', name: 'Video 2' },
    ],
    boxes: [
      { id: 'v1_a', track: 'v1', start: 0, frames: 73, cut: true, prompt: 'v1 first', seed: 1 },
      { id: 'v2_a', track: 'v2', start: 0, frames: 73, cut: false, prompt: 'v2 first', seed: 2 },
      { id: 'v1_b', track: 'v1', start: 73, frames: 68, cut: false, prompt: 'v1 continues', seed: 3 },
    ],
  };
  const { editor: e1 } = makeHistoryEditor(interleavedDoc, {
    showUndoToast: (msg) => interleavedToasts.push(msg),
  });
  e1.select(0);
  e1.addVideo();
  assert.equal(e1.state.boxes[0].layers?.length, 1);
  assert.equal(e1.state.boxes[1].cut, false, 'v2_a at index + 1 must not be mutated');
  assert.equal(e1.state.boxes[2].cut, true, 'v1_b (true track follower at idx 2) must switch to Cut');
  assert.equal(interleavedToasts.at(-1), 'Added video to clip 1 and switched clip 3 to Cut');

  // Case B: Out-of-order boxes where the stacked clip is the LAST element of state.boxes
  // and its adjacent follower on v1 is at index 0. Must not throw TypeError!
  const outOfOrderToasts = [];
  const outOfOrderDoc = {
    version: 1,
    prompt: '',
    requires: ['timeline-tracks-1'],
    tracks: [
      { id: 'v1', type: 'video', name: 'Video 1' },
      { id: 'v2', type: 'video', name: 'Video 2' },
    ],
    boxes: [
      { id: 'v1_b', track: 'v1', start: 73, frames: 68, cut: false, prompt: 'v1 follower at idx 0', seed: 1 },
      { id: 'v2_a', track: 'v2', start: 0, frames: 73, cut: true, prompt: 'v2 clip', seed: 2 },
      { id: 'v1_a', track: 'v1', start: 0, frames: 73, cut: true, prompt: 'v1 leader at last idx', seed: 3 },
    ],
  };
  const { editor: e2 } = makeHistoryEditor(outOfOrderDoc, {
    showUndoToast: (msg) => outOfOrderToasts.push(msg),
  });
  e2.select(2);
  e2.addVideo();
  assert.equal(e2.state.boxes[2].layers?.length, 1);
  assert.equal(e2.state.boxes[0].cut, true, 'v1_b at idx 0 must switch to Cut');
  assert.equal(outOfOrderToasts.at(-1), 'Added video to clip 3 and switched clip 1 to Cut');
});

test('clip-edits-1 protection guards box.patches and explicit trim_out === rendered on standard and freeze clips', () => {
  const doc = {
    version: 1,
    prompt: '',
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'std', frames: 73, cut: true, prompt: 'plain', seed: 1 },
      {
        id: 'patched_std',
        frames: 73,
        cut: true,
        prompt: 'patched standard',
        seed: 2,
        patches: [{ id: 'p1', kind: 'ai_chunk', in_frame: 10, out_frame: 60 }],
      },
      {
        id: 'patched_freeze',
        frames: 24,
        exact: true,
        cut: true,
        prompt: 'patched freeze',
        seed: 3,
        freeze: { source_take: 'take_f', source_frame: 2, frames: 24 },
        patches: [{ id: 'p2', kind: 'ai_chunk', in_frame: 0, out_frame: 20 }],
      },
      {
        id: 'explicit_trim_std',
        frames: 73,
        cut: true,
        prompt: 'explicit trim_out === rendered',
        seed: 4,
        trim_out: 73,
      },
      {
        id: 'explicit_trim_freeze',
        frames: 24,
        exact: true,
        cut: true,
        prompt: 'explicit trim_out === freeze.frames',
        seed: 5,
        freeze: { source_take: 'take_f2', source_frame: 1, frames: 24 },
        trim_out: 24,
      },
    ],
  };
  const { editor } = makeHistoryEditor(doc);
  const summary = summarizeBulkSelection(editor.state, [0, 1, 2, 3, 4]);
  assert.deepEqual(summary.framesEligible, [0]);
  assert.deepEqual(summary.exactEligible, [0]);
  assert.equal(summary.protectedLengthCount, 4);
  assert.equal(summary.freezeCount, 2);
  assert.equal(summary.editableFreezeCount, 0);

  // Shrink to 12 frames: only plain std (idx 0) changes; patched and explicit-trim clips remain untouched.
  const framesRes = applyBulkFrames(editor.state, [0, 1, 2, 3, 4], 12, 22);
  assert.equal(framesRes.changed, true);
  assert.equal(framesRes.skippedProtected, 4);
  assert.equal(framesRes.updatedFreeze, 0);
  assert.equal(editor.state.boxes[0].frames, 22); // min fresh 17*1 + 5
  assert.equal(editor.state.boxes[1].frames, 73);
  assert.equal(editor.state.boxes[1].patches[0].out_frame, 60);
  assert.equal(editor.state.boxes[2].freeze.frames, 24);
  assert.equal(editor.state.boxes[2].patches[0].out_frame, 20);
  assert.equal(editor.state.boxes[3].frames, 73);
  assert.equal(editor.state.boxes[3].trim_out, 73);
  assert.equal(editor.state.boxes[4].freeze.frames, 24);
  assert.equal(editor.state.boxes[4].trim_out, 24);

  // Exact toggle also skips all 4 protected clips as skippedProtected (no skippedFreeze double-count).
  const exactRes = applyBulkExact(editor.state, [0, 1, 2, 3, 4], true, 22);
  assert.equal(exactRes.changed, true);
  assert.equal(exactRes.skippedProtected, 4);
  assert.equal(exactRes.skippedFreeze, 0);
  assert.equal(Boolean(editor.state.boxes[0].exact), true);
  assert.equal(Boolean(editor.state.boxes[1].exact), false);
  assert.equal(Boolean(editor.state.boxes[3].exact), false);
});

test('multi-track applyBulkJoin switches 3+ adjacent Cut clips to Continue cleanly without checkerboard skipping', () => {
  // Out-of-order boxes on v1: c0 (0..73), c1 (73..146), c2 (146..219), c3 (219..292), plus unselected c4 (292..365).
  const doc = {
    version: 1,
    prompt: '',
    requires: ['timeline-tracks-1'],
    tracks: [{ id: 'v1', type: 'video', name: 'Video 1' }],
    boxes: [
      { id: 'c2', track: 'v1', start: 146, frames: 73, cut: true, prompt: 'third', seed: 3 },
      { id: 'c0', track: 'v1', start: 0, frames: 73, cut: true, prompt: 'first', seed: 1 },
      { id: 'c3', track: 'v1', start: 219, frames: 73, cut: true, prompt: 'fourth', seed: 4 },
      { id: 'c1', track: 'v1', start: 73, frames: 73, cut: true, prompt: 'second', seed: 2 },
      { id: 'c4', track: 'v1', start: 292, frames: 73, cut: true, prompt: 'unselected fifth', seed: 5 },
    ],
  };
  const { editor } = makeHistoryEditor(doc);
  const res = applyBulkJoin(editor.state, [0, 1, 2, 3], 'continue', 22);
  assert.equal(res.changed, true);
  assert.equal(res.skippedTrackStartCount, 1);
  assert.equal(res.skippedGapCount, 0);

  const byId = Object.fromEntries(editor.state.boxes.map((b) => [b.id, b]));
  assert.equal(byId.c0.cut, true);
  assert.equal(byId.c0.start, 0);
  assert.equal(byId.c0.frames, 73);
  assert.equal(byId.c1.cut, false);
  assert.equal(byId.c1.start, 73);
  assert.equal(byId.c1.frames, 68);
  assert.equal(byId.c2.cut, false);
  assert.equal(byId.c2.start, 141);
  assert.equal(byId.c2.frames, 68);
  assert.equal(byId.c3.cut, false);
  assert.equal(byId.c3.start, 209);
  assert.equal(byId.c3.frames, 68);
  // Unselected c4 stays at 292 untouched.
  assert.equal(byId.c4.cut, true);
  assert.equal(byId.c4.start, 292);
});

test('summarizeBulkSelection and applyBulkJoin allow Cut and New scene on gap-preceded clips while separating gap skips from track-start skips', () => {
  const doc = {
    version: 1,
    prompt: '',
    requires: ['timeline-tracks-1'],
    tracks: [{ id: 'v1', type: 'video', name: 'Video 1' }],
    boxes: [
      { id: 'c0', track: 'v1', start: 0, frames: 73, cut: true, prompt: 'track start', seed: 1 },
      // 20-frame gap before c1!
      { id: 'c1', track: 'v1', start: 93, frames: 73, cut: false, prompt: 'after gap', seed: 2 },
    ],
  };
  const { editor } = makeHistoryEditor(doc);
  const summary = summarizeBulkSelection(editor.state, [0, 1]);
  assert.deepEqual(summary.joinEligible, [1]);
  assert.deepEqual(summary.continueEligible, []);
  assert.equal(summary.trackStartCount, 1);
  assert.equal(summary.gapPrecededCount, 1);

  // Hints distinguish track-start from gap-preceded clips.
  editor.setSelectedIds(['c0', 'c1']);
  assert.equal(editor.bulkInspector.joinSelect.disabled, false);
  assert.match(editor.bulkInspector.firstClipHint.textContent, /1 track-start clip/);
  assert.match(editor.bulkInspector.firstClipHint.textContent, /1 gap-preceded clip/);

  // Bulk 'new_scene' and 'cut' succeed on gap-preceded c1 while skipping track-start c0.
  const newSceneRes = applyBulkJoin(editor.state, [0, 1], 'new_scene', 22);
  assert.equal(newSceneRes.changed, true);
  assert.equal(newSceneRes.skippedTrackStartCount, 1);
  assert.equal(newSceneRes.skippedGapCount, 0);
  assert.equal(editor.state.boxes[1].cut, true);
  assert.equal(editor.state.boxes[1].new_scene, true);

  const cutRes = applyBulkJoin(editor.state, [0, 1], 'cut', 22);
  assert.equal(cutRes.changed, true);
  assert.equal(cutRes.skippedTrackStartCount, 1);
  assert.equal(cutRes.skippedGapCount, 0);
  assert.equal(editor.state.boxes[1].cut, true);
  assert.equal(Boolean(editor.state.boxes[1].new_scene), false);

  // Bulk 'continue' skips c0 as track-start and c1 as gap-preceded.
  editor.bulkInspector.joinSelect.value = 'continue';
  editor.bulkInspector.joinSelect.fire('change');
  assert.equal(editor.state.boxes[1].cut, true);
  assert.match(editor.bulkInspector.noticeEl.textContent, /Skipped 1 track-start clip/);
  assert.match(editor.bulkInspector.noticeEl.textContent, /Skipped 1 gap-preceded clip/);
});

test('extractClipAttributes reads updated box.freeze.frames instead of stale box.frames', () => {
  const doc = {
    version: 1,
    prompt: '',
    requires: ['clip-edits-1'],
    boxes: [
      {
        id: 'f1',
        frames: 24,
        exact: true,
        cut: true,
        prompt: 'freeze',
        seed: 1,
        freeze: { source_take: 'take_a', source_frame: 5, frames: 24 },
      },
      { id: 'b2', frames: 73, cut: true, prompt: 'target', seed: 2 },
    ],
  };
  const { editor } = makeHistoryEditor(doc);
  // Bulk-resize freeze hold in place from 24 to 60 (box.frames remains 24).
  applyBulkFrames(editor.state, [0], 60, 22);
  assert.equal(editor.state.boxes[0].freeze.frames, 60);

  const attrs = extractClipAttributes(editor.state, 0);
  assert.equal(attrs.frames, 60);
});

test('applyBulkMutation flushes pending typing and rolls back state on mutator error or failed commit', async () => {
  const undoToasts = [];
  const { editor, calls } = makeHistoryEditor(makeFiveClipDoc(), {
    showUndoToast: (msg) => undoToasts.push(msg),
  });
  editor.setSelectedIds(['b2', 'b3']);

  // 1. flushTyping() is called before snapshotting `before`.
  let flushed = 0;
  const origFlush = editor.flushTyping.bind(editor);
  editor.flushTyping = () => {
    flushed += 1;
    origFlush();
  };
  const beforeNoop = model.serialize(editor.state);
  editor.applyBulkMutation(() => false);
  assert.equal(flushed, 1);
  assert.equal(model.serialize(editor.state), beforeNoop);

  // 2. If mutator throws, state is rolled back and applyBulkMutation returns false without committing.
  const writesBeforeThrow = calls.writes;
  const undoStepsBeforeThrow = calls.undoStep;
  const throwRes = editor.applyBulkMutation((indices) => {
    editor.state.boxes[indices[0]].memory = 'scene_tail';
    throw new Error('boom');
  });
  assert.equal(throwRes, false);
  assert.equal(editor.state.boxes[1].memory, 'scene', 'state must be restored after mutator throws');
  assert.equal(calls.writes, writesBeforeThrow);
  assert.equal(calls.undoStep, undoStepsBeforeThrow);

  // 3. If commit() returns false (failed writeState), state is rolled back, returns false, and pasteAttributes emits no undo toast.
  editor.select(0);
  editor.copyAttributes();
  editor.setSelectedIds(['b2', 'b3']);
  const origCommit = editor.commit.bind(editor);
  editor.commit = () => false;
  const beforeFailedCommit = model.serialize(editor.state);
  const pasteRes = await editor.pasteAttributes({ groups: ['memory'], skipDialog: true });
  editor.commit = origCommit;
  assert.equal(pasteRes, false);
  assert.equal(model.serialize(editor.state), beforeFailedCommit, 'state must be restored when commit() returns false');
  assert.equal(undoToasts.length, 0, 'failed commit must not emit a false undo toast');
});

test('trimmed freeze clips avoid contradictory hints, clamp hold duration to IMPORTED_MAX_FRAMES, and are not double-counted on paste', () => {
  const doc = {
    version: 1,
    prompt: '',
    requires: ['clip-edits-1'],
    boxes: [
      {
        id: 'trimmed_freeze',
        frames: 48,
        exact: true,
        cut: true,
        prompt: 'trimmed freeze',
        seed: 1,
        trim_in: 4,
        freeze: { source_take: 't1', source_frame: 0, frames: 48 },
      },
      {
        id: 'editable_freeze',
        frames: 24,
        exact: true,
        cut: true,
        prompt: 'editable freeze',
        seed: 2,
        freeze: { source_take: 't2', source_frame: 0, frames: 24 },
      },
      { id: 'std', frames: 73, cut: true, prompt: 'plain', seed: 3 },
    ],
  };
  const { editor } = makeHistoryEditor(doc);

  // Selecting only trimmed_freeze + std: shows protected hint, NOT contradictory freeze hold-update hint.
  editor.setSelectedIds(['trimmed_freeze', 'std']);
  assert.match(editor.bulkInspector.importedHint.textContent, /1 trimmed\/retimed\/take-pinned clip/);
  assert.doesNotMatch(editor.bulkInspector.importedHint.textContent, /will update hold duration only/);

  // Pasting length onto trimmed_freeze does NOT double-count it as both skippedFreeze and skippedProtected.
  const clipAttrs = extractClipAttributes(editor.state, 2);
  const pasteRes = applyPasteAttributes(editor.state, [0], clipAttrs, ['length'], 22);
  assert.equal(pasteRes.changed, false);
  assert.equal(pasteRes.notes.some((n) => /trimmed\/retimed\/take-pinned/.test(n)), true);
  assert.equal(pasteRes.notes.some((n) => /freeze-frame/.test(n)), false);

  // Clamping hold duration to model.IMPORTED_MAX_FRAMES on editable_freeze.
  const clampRes = applyBulkFrames(editor.state, [1], model.IMPORTED_MAX_FRAMES + 5000, 22);
  assert.equal(clampRes.changed, true);
  assert.equal(editor.state.boxes[1].freeze.frames, model.IMPORTED_MAX_FRAMES);
});

test('bulk length, exact, and paste-length edits skip untrimmed retimed clips without wiping retiming fields', () => {
  const doc = {
    version: 1,
    prompt: '',
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'std', frames: 73, cut: true, prompt: 'plain', seed: 1 },
      { id: 'fast', frames: 68, cut: false, prompt: '2x speed', seed: 2, speed: 2.0 },
      { id: 'rev', frames: 68, cut: false, prompt: 'reversed', seed: 3, reverse: true },
      { id: 'varispeed', frames: 68, cut: false, prompt: 'pitch off', seed: 4, speed: 0.5, audio_pitch_preserve: false },
    ],
  };
  const { editor } = makeHistoryEditor(doc);
  editor.setSelectedIds(['std', 'fast', 'rev', 'varispeed']);

  // Selection hint reports 3 protected clips.
  assert.equal(editor.bulkInspector.importedHint.hidden, false);
  assert.match(editor.bulkInspector.importedHint.textContent, /3 trimmed\/retimed\/take-pinned clips/);

  // Bulk length edit updates std only and preserves speed/reverse/audio_pitch_preserve on retimed clips.
  const framesRes = applyBulkFrames(editor.state, [0, 1, 2, 3], 107, 22);
  assert.equal(framesRes.changed, true);
  assert.equal(framesRes.skippedProtected, 3);
  assert.equal(editor.state.boxes[0].frames, 107);
  assert.equal(editor.state.boxes[1].frames, 68);
  assert.equal(editor.state.boxes[1].speed, 2.0);
  assert.equal(editor.state.boxes[2].frames, 68);
  assert.equal(editor.state.boxes[2].reverse, true);
  assert.equal(editor.state.boxes[3].frames, 68);
  assert.equal(editor.state.boxes[3].speed, 0.5);
  assert.equal(editor.state.boxes[3].audio_pitch_preserve, false);

  // Bulk exact edit updates std only and preserves retiming fields.
  const exactRes = applyBulkExact(editor.state, [0, 1, 2, 3], true, 22);
  assert.equal(exactRes.changed, true);
  assert.equal(exactRes.skippedProtected, 3);
  assert.equal(Boolean(editor.state.boxes[0].exact), true);
  assert.equal(Boolean(editor.state.boxes[1].exact), false);
  assert.equal(editor.state.boxes[1].speed, 2.0);
  assert.equal(editor.state.boxes[2].reverse, true);
  assert.equal(editor.state.boxes[3].audio_pitch_preserve, false);

  // Paste length onto retimed clips skips them and reports the retimed notice without wiping fields.
  const srcAttrs = extractClipAttributes(editor.state, 0);
  const pasteRes = applyPasteAttributes(editor.state, [1, 2, 3], srcAttrs, ['length'], 22);
  assert.equal(pasteRes.changed, false);
  assert.equal(pasteRes.notes.some((n) => /Skipped 3 trimmed\/retimed\/take-pinned clips/.test(n)), true);
  assert.equal(editor.state.boxes[1].speed, 2.0);
  assert.equal(editor.state.boxes[2].reverse, true);
  assert.equal(editor.state.boxes[3].speed, 0.5);
  assert.equal(editor.state.boxes[3].audio_pitch_preserve, false);
});

test('cold-load Bulk Inspector + Add LoRA awaits /h3c/loras, shows loading state, adds first LoRA on first click, and skips imported/freeze clips', async () => {
  let resolveLoras = null;
  let listCalls = 0;
  const doc = {
    version: 1,
    prompt: '',
    boxes: [
      { id: 'b1', frames: 73, cut: true, prompt: 'Clip 1', seed: 1 },
      { id: 'b2', frames: 68, cut: false, prompt: 'Clip 2', seed: 2 },
      { id: 'imp', frames: 72, cut: true, imported: true, imported_frames: 72, prompt: 'Imported', seed: 3 },
      { id: 'frz', frames: 48, cut: true, freeze: { source_take: 'take_a', source_frame: 0, frames: 48 }, prompt: 'Freeze', seed: 4 },
    ],
  };
  const { editor } = makeHistoryEditor(doc, {
    listLoras: () => {
      listCalls += 1;
      return new Promise((resolve) => { resolveLoras = resolve; });
    },
  });
  // Simulate cold session (loraChoices has never been loaded).
  editor.loraChoices = null;
  editor.setSelectedIds(['b1', 'b2', 'imp', 'frz']);
  assert.equal(listCalls, 0);

  // First click enters loading state without false empty-library notice.
  editor.bulkInspector.loraAddBtn.click();
  assert.equal(listCalls, 1);
  assert.equal(editor.bulkInspector.loraAddBtn.disabled, true);
  assert.equal(editor.bulkInspector.loraAddBtn.textContent, 'Loading LoRAs…');
  assert.equal(editor.bulkInspector.noticeEl.hidden, true);

  // Second click while in-flight is ignored and does not trigger duplicate fetch.
  editor.bulkInspector.loraAddBtn.click();
  assert.equal(listCalls, 1);

  resolveLoras(['style_first.safetensors', 'style_second.safetensors']);
  await flush();

  assert.equal(editor.bulkInspector.loraAddBtn.disabled, false);
  assert.equal(editor.bulkInspector.loraAddBtn.textContent, '+ Add LoRA');
  assert.equal(editor.state.boxes[0].lora_overrides?.[0]?.name, 'style_first.safetensors');
  assert.equal(editor.state.boxes[1].lora_overrides?.[0]?.name, 'style_first.safetensors');
  assert.equal(editor.state.boxes[2].lora_overrides, undefined, 'Imported clip must be skipped');
  assert.equal(editor.state.boxes[3].lora_overrides, undefined, 'Freeze clip must be skipped');
  assert.match(editor.bulkInspector.noticeEl.textContent, /Skipped 2 imported\/freeze clips/);
});

test('cold-load Bulk Inspector + Add LoRA reports accurate notices on empty library or fetch failure', async () => {
  // Empty list case
  const { editor: emptyEditor } = makeHistoryEditor(makeFiveClipDoc(), {
    listLoras: async () => [],
  });
  emptyEditor.loraChoices = null;
  emptyEditor.setSelectedIds(['b4', 'b5']);
  emptyEditor.bulkInspector.loraAddBtn.click();
  await flush();
  assert.equal(emptyEditor.state.boxes[3].lora_overrides, undefined);
  assert.equal(emptyEditor.bulkInspector.noticeEl.hidden, false);
  assert.match(emptyEditor.bulkInspector.noticeEl.textContent, /No installed LoRAs found in models\/loras/);

  // Fetch failure case
  const { editor: failEditor } = makeHistoryEditor(makeFiveClipDoc(), {
    listLoras: async () => { throw new Error('HTTP 500 from /h3c/loras'); },
  });
  failEditor.loraChoices = null;
  failEditor.setSelectedIds(['b4', 'b5']);
  failEditor.bulkInspector.loraAddBtn.click();
  await flush();
  assert.equal(failEditor.state.boxes[3].lora_overrides, undefined);
  assert.equal(failEditor.bulkInspector.noticeEl.hidden, false);
  assert.match(failEditor.bulkInspector.noticeEl.textContent, /HTTP 500 from \/h3c\/loras/);
  assert.equal(failEditor.bulkInspector.loraErrorEl.hidden, false);
  assert.match(failEditor.bulkInspector.loraErrorEl.textContent, /HTTP 500 from \/h3c\/loras/);
});

test('cold-load Bulk Inspector + Add LoRA does not mutate clips if selection changes, clears, or enters read-only mode during fetch', async () => {
  // 1. Selection changes while fetch is pending
  let resolve1 = null;
  const { editor: ed1 } = makeHistoryEditor(makeFiveClipDoc(), {
    listLoras: () => new Promise((resolve) => { resolve1 = resolve; }),
  });
  ed1.loraChoices = null;
  ed1.setSelectedIds(['b4', 'b5']);
  ed1.bulkInspector.loraAddBtn.click();
  ed1.setSelectedIds(['b3', 'b4']);
  resolve1(['style_a.safetensors']);
  await flush();
  assert.equal(ed1.state.boxes[2].lora_overrides, undefined);
  assert.equal(ed1.state.boxes[3].lora_overrides, undefined);
  assert.equal(ed1.state.boxes[4].lora_overrides, undefined);

  // 2. Selection clears to single clip while fetch is pending
  let resolve2 = null;
  const { editor: ed2 } = makeHistoryEditor(makeFiveClipDoc(), {
    listLoras: () => new Promise((resolve) => { resolve2 = resolve; }),
  });
  ed2.loraChoices = null;
  ed2.setSelectedIds(['b4', 'b5']);
  ed2.bulkInspector.loraAddBtn.click();
  ed2.bulkInspector.clearBtn.click();
  resolve2(['style_a.safetensors']);
  await flush();
  assert.equal(ed2.state.boxes[3].lora_overrides, undefined);
  assert.equal(ed2.state.boxes[4].lora_overrides, undefined);

  // 3. Enters read-only mode while fetch is pending
  let resolve3 = null;
  const { editor: ed3 } = makeHistoryEditor(makeFiveClipDoc(), {
    listLoras: () => new Promise((resolve) => { resolve3 = resolve; }),
  });
  ed3.loraChoices = null;
  ed3.setSelectedIds(['b4', 'b5']);
  ed3.bulkInspector.loraAddBtn.click();
  ed3.state.requires = ['future-feature-99'];
  resolve3(['style_a.safetensors']);
  await flush();
  assert.equal(ed3.state.boxes[3].lora_overrides, undefined);
  assert.equal(ed3.state.boxes[4].lora_overrides, undefined);
});

test('opening Bulk Inspector on clips with saved LoRAs refreshes dropdown options once /h3c/loras finishes', async () => {
  let resolveLoras = null;
  const doc = {
    version: 1,
    requires: ['clip-loras-1'],
    boxes: [
      { id: 'b1', frames: 73, cut: true, prompt: 'p1', seed: 1, lora_overrides: [{ name: 'style_a.safetensors', strength_model: 0.8, enabled: true }] },
      { id: 'b2', frames: 68, cut: false, prompt: 'p2', seed: 2, lora_overrides: [{ name: 'style_a.safetensors', strength_model: 0.8, enabled: true }] },
    ],
  };
  const { editor } = makeHistoryEditor(doc, {
    listLoras: () => new Promise((resolve) => { resolveLoras = resolve; }),
  });
  editor.loraChoices = null;
  editor.setSelectedIds(['b1', 'b2']);

  // Before resolution, only the saved LoRA option is shown.
  const selectBefore = findAll(editor.bulkInspector.loraListEl, (n) => n.tagName === 'SELECT')[0];
  assert.equal(findAll(selectBefore, (n) => n.tagName === 'OPTION').length, 1);

  resolveLoras(['style_a.safetensors', 'style_b.safetensors', 'style_c.safetensors']);
  await flush();

  // After resolution, Bulk Inspector automatically re-renders with all installed LoRAs.
  const selectAfter = findAll(editor.bulkInspector.loraListEl, (n) => n.tagName === 'SELECT')[0];
  const opts = findAll(selectAfter, (n) => n.tagName === 'OPTION').map((o) => o.value);
  assert.deepEqual(opts, ['style_a.safetensors', 'style_b.safetensors', 'style_c.safetensors']);
  assert.equal(selectAfter.value, 'style_a.safetensors');
});

test('Bulk Inspector normalizes Windows backslash LoRA paths, flags missing LoRA files without mutating saved names, and wires H3C_ClipLoraRouter', async () => {
  let wired = false;
  let wireCalls = 0;
  const doc = {
    version: 1,
    requires: ['clip-loras-1'],
    boxes: [
      {
        id: 'b1',
        frames: 73,
        cut: true,
        prompt: 'p1',
        seed: 1,
        lora_overrides: [
          { name: 'packs\\win_style.safetensors', strength_model: 0.7, enabled: true },
          { name: 'deleted_pack.safetensors', strength_model: 0.5, enabled: true },
        ],
      },
      {
        id: 'b2',
        frames: 68,
        cut: false,
        prompt: 'p2',
        seed: 2,
        lora_overrides: [
          { name: 'packs\\win_style.safetensors', strength_model: 0.7, enabled: true },
          { name: 'deleted_pack.safetensors', strength_model: 0.5, enabled: true },
        ],
      },
    ],
  };
  const { editor, host } = makeHistoryEditor(doc, {
    listLoras: async () => ['packs/win_style.safetensors', 'other.safetensors'],
    hasClipLoraRouter: () => wired,
    wireClipLoraRouter: () => {
      wireCalls += 1;
      wired = true;
      return { ok: true, wired: true, fallback: false };
    },
  });
  editor.loraChoices = null;
  editor.setSelectedIds(['b1', 'b2']);
  await flush();

  const rows = findAll(editor.bulkInspector.loraListEl, (n) => n.classList?.contains?.('h3ct-lora-row'));
  assert.equal(rows.length, 2);

  // Row 0: Windows backslash saved name matches forward-slash installed name without missing warning.
  assert.equal(rows[0].classList.contains('is-missing'), false);
  const winSelect = findAll(rows[0], (n) => n.tagName === 'SELECT')[0];
  assert.equal(winSelect.value, 'packs\\win_style.safetensors');
  const winOptions = findAll(winSelect, (n) => n.tagName === 'OPTION');
  assert.equal(winOptions[0].value, 'packs\\win_style.safetensors');
  assert.equal(winOptions[0].textContent, 'packs\\win_style.safetensors');

  // Row 1: Deleted LoRA is clearly marked missing while preserving the saved filename.
  assert.equal(rows[1].classList.contains('is-missing'), true);
  const missingSelect = findAll(rows[1], (n) => n.tagName === 'SELECT')[0];
  assert.equal(missingSelect.classList.contains('is-missing'), true);
  assert.equal(missingSelect.value, 'deleted_pack.safetensors');
  const missingOptions = findAll(missingSelect, (n) => n.tagName === 'OPTION');
  assert.equal(missingOptions[0].value, 'deleted_pack.safetensors');
  assert.equal(missingOptions[0].textContent, 'deleted_pack.safetensors (missing)');

  assert.equal(editor.bulkInspector.loraMissingEl.hidden, false);
  assert.match(editor.bulkInspector.loraMissingEl.textContent, /Missing LoRA file in models\/loras: deleted_pack\.safetensors/);

  // Saved timeline JSON preserves raw filenames untouched.
  const saved = JSON.parse(host.read());
  assert.equal(saved.boxes[0].lora_overrides[0].name, 'packs\\win_style.safetensors');
  assert.equal(saved.boxes[0].lora_overrides[1].name, 'deleted_pack.safetensors');

  // Disconnected H3C_ClipLoraRouter banner renders with working one-click wire button.
  assert.equal(editor.bulkInspector.loraRouterWrap.hidden, false);
  const warningCard = findAll(editor.bulkInspector.loraRouterWrap, (n) => n.classList?.contains?.('h3ct-lora-warning'))[0];
  assert.ok(warningCard, 'Bulk Inspector must render router warning banner');
  assert.equal(warningCard.classList.contains('connected'), false);
  assert.match(warningCard.textContent, /H3 Clip LoRA Router not connected/);

  const wireBtn = findAll(warningCard, (n) => n.tagName === 'BUTTON' && n.textContent.includes('Insert H3 Clip LoRA Router'))[0];
  assert.ok(wireBtn, 'Bulk Inspector must render Insert H3 Clip LoRA Router button');
  assert.equal(wireBtn.classList.contains('h3ct-button'), true, 'Wire button must keep .h3ct-button styling');
  assert.equal(wireBtn.classList.contains('h3ct-btn'), false);
  wireBtn.click();

  assert.equal(wireCalls, 1);
  assert.equal(warningCard.classList.contains('connected'), true);
  assert.match(warningCard.textContent, /H3 Clip LoRA Router connected/);
});

test('Bulk Inspector fetch failure with saved LoRAs does not loop, keeps alert visible, and retries on + Add LoRA click', async () => {
  let listCalls = 0;
  let shouldFail = true;
  const doc = {
    version: 1,
    requires: ['clip-loras-1'],
    prompt: '',
    boxes: [
      { id: 'b1', frames: 73, cut: true, prompt: 'p1', seed: 1, lora_overrides: [{ name: 'saved.safetensors', strength_model: 0.8, enabled: true }] },
      { id: 'b2', frames: 68, cut: false, prompt: 'p2', seed: 2, lora_overrides: [{ name: 'saved.safetensors', strength_model: 0.8, enabled: true }] },
    ],
  };
  const { editor } = makeHistoryEditor(doc, {
    listLoras: async () => {
      listCalls += 1;
      if (shouldFail) throw new Error('HTTP 502 Bad Gateway');
      return ['saved.safetensors', 'fresh.safetensors'];
    },
  });
  editor.loraChoices = null;
  editor.setSelectedIds(['b1', 'b2']);
  await flush();
  await new Promise((r) => setTimeout(r, 10));

  // Must not loop on /h3c/loras; error banner remains visible and + Add LoRA is enabled & not loading.
  assert.equal(listCalls, 1, 'Failed /h3c/loras fetch must not trigger a Bulk Inspector retry loop');
  assert.equal(editor.loraLoading, false);
  assert.equal(editor.bulkInspector.loraErrorEl.hidden, false);
  assert.equal(editor.bulkInspector.loraErrorEl.getAttribute('role'), 'alert');
  assert.equal(editor.bulkInspector.loraMissingEl.getAttribute('aria-live'), 'polite');
  assert.match(editor.bulkInspector.loraErrorEl.textContent, /HTTP 502 Bad Gateway/);
  assert.equal(editor.bulkInspector.loraAddBtn.disabled, false);
  assert.equal(editor.bulkInspector.loraAddBtn.textContent, '+ Add LoRA');
  assert.equal(editor.bulkInspector.loraAddBtn.getAttribute('aria-busy'), null);

  // Passive re-render must stay quiet.
  editor.bulkInspector.render();
  await flush();
  assert.equal(listCalls, 1);

  // Explicit + Add LoRA click retries with { force: true } and succeeds once endpoint recovers.
  shouldFail = false;
  editor.bulkInspector.loraAddBtn.click();
  await flush();
  assert.equal(listCalls, 2);
  assert.equal(editor.bulkInspector.loraErrorEl.hidden, true);
  assert.deepEqual(
    editor.state.boxes[0].lora_overrides.map((o) => o.name),
    ['saved.safetensors', 'fresh.safetensors'],
  );
  assert.deepEqual(
    editor.state.boxes[1].lora_overrides.map((o) => o.name),
    ['saved.safetensors', 'fresh.safetensors'],
  );
});

test('Bulk Inspector cold-load + Add LoRA aborts cleanly if editor is destroyed in-flight and does not leak stale loraError on empty list', async () => {
  // 1. Destroyed while in-flight
  let resolveFetch = null;
  let writes = 0;
  const { editor, host } = makeHistoryEditor(makeFiveClipDoc(), {
    listLoras: () => new Promise((resolve) => { resolveFetch = resolve; }),
  });
  const origWrite = host.write.bind(host);
  host.write = (text) => { writes += 1; origWrite(text); };
  editor.loraChoices = null;
  editor.setSelectedIds(['b4', 'b5']);
  editor.bulkInspector.loraAddBtn.click();
  assert.equal(editor.bulkInspector.loraAddBtn.getAttribute('aria-busy'), 'true');
  assert.equal(editor.bulkInspector._loraAddPending, true);

  const writesBeforeDestroy = writes;
  editor.destroy();
  resolveFetch(['style_a.safetensors']);
  await flush();

  assert.equal(editor.bulkInspector._loraAddPending, false, 'finally block must reset _loraAddPending');
  assert.equal(writes, writesBeforeDestroy, 'Destroyed editor must not write to host');
  assert.equal(editor.state.boxes[3].lora_overrides, undefined);
  assert.equal(editor.state.boxes[4].lora_overrides, undefined);

  // 2. Empty loraChoices ([]) must show empty-library notice even if a stale loraError is present
  const { editor: emptyEd } = makeHistoryEditor(makeFiveClipDoc(), {
    listLoras: async () => [],
  });
  emptyEd.loraChoices = [];
  emptyEd.loraError = 'Stale router warning';
  emptyEd.setSelectedIds(['b4', 'b5']);
  emptyEd.bulkInspector.loraAddBtn.click();
  assert.match(emptyEd.bulkInspector.noticeEl.textContent, /No installed LoRAs found in models\/loras/);
});

test('Bulk Inspector renders interactive continuity weight catalog strip for uniform and mixed selections and supports Add to selected clips', async () => {
  const weights = [
    {
      filename: 'h3_seam_continuity_lora_v1.safetensors',
      kind: 'dit_lora',
      storage: 'bundled',
      available: true,
      sha256_verified: true,
      size_bytes: 2528872,
      sha256: 'b354ea6c5ead0e6a4d1b160fd0e88bb1ddc728729d3c47a2a52bb51468f5c976',
      compatible_nodes: ['H3C_ContinuationModel', 'H3C_ClipLoraRouter'],
    },
    {
      filename: 'h3_seam_transition_adapter_v1.safetensors',
      kind: 'seam_adapter',
      storage: 'bundled',
      available: true,
      sha256_verified: true,
      size_bytes: 23760,
      sha256: '973cda21f75b10d2b5a017357a3dece8b91f76aa0f7e72b280ab199b727813f6',
      compatible_nodes: ['H3C_ContinuityProtection', 'H3C_SeamLatentPolish'],
    },
  ];
  const doc = {
    version: 1,
    prompt: '',
    boxes: [
      { id: 'b1', frames: 73, cut: true, prompt: 'Clip 1', seed: 1, lora_overrides: [{ name: 'style_a.safetensors', strength_model: 0.5, enabled: true }] },
      { id: 'b2', frames: 68, cut: false, prompt: 'Clip 2', seed: 2 },
      { id: 'b3', frames: 68, cut: false, prompt: 'Clip 3', seed: 3 },
      { id: 'imp', frames: 72, cut: true, imported: true, imported_frames: 72, prompt: 'Imported', seed: 4 },
    ],
  };

  let installedLoras = [];
  const { editor } = makeHistoryEditor(doc, {
    continuityWeights: () => weights,
    listLoras: async () => installedLoras,
  });

  // 1. Mixed selection (b1 has LoRA, b2 does not) with empty models/loras/
  editor.loraChoices = [];
  editor.setSelectedIds(['b1', 'b2']);
  const bulk = editor.bulkInspector;
  assert.equal(bulk.loraMixedRow.hidden, false);
  assert.equal(bulk.loraCatalogEl.hidden, false);

  const mixedChips = findAll(bulk.loraCatalogEl, (n) => n.tagName === 'BUTTON' && n.classList?.contains?.('h3ct-lora-weight-chip'));
  assert.equal(mixedChips.length, 2);
  assert.equal(mixedChips[0].textContent, 'Seam LoRA: Bundled · Not in models/loras');
  assert.match(mixedChips[0].className, /is-warn/);
  assert.equal(mixedChips[1].textContent, 'Seam adapter: Verified');
  assert.match(mixedChips[1].className, /is-verified/);

  mixedChips[0].click();
  assert.equal(bulk._loraCatalog.popoverEl.hidden, false);
  assert.equal(bulk._loraCatalog.quickAddBtn.textContent, 'Add to selected clips');
  assert.equal(bulk._loraCatalog.quickAddBtn.disabled, true);

  // 2. Uniform selection (b2, b3, imp) with Seam LoRA installed in models/loras/ -> quick-add attaches to eligible clips only.
  installedLoras = ['h3_seam_continuity_lora_v1.safetensors'];
  editor.loraChoices = null;
  await editor.ensureLorasLoaded({ force: true });
  editor.setSelectedIds(['b2', 'b3', 'imp']);
  assert.equal(bulk.loraMixedRow.hidden, true);
  assert.equal(bulk.loraCatalogEl.hidden, false);

  const uniformChips = findAll(bulk.loraCatalogEl, (n) => n.tagName === 'BUTTON' && n.classList?.contains?.('h3ct-lora-weight-chip'));
  assert.equal(uniformChips[0].textContent, 'Seam LoRA: Verified · Router');
  assert.match(uniformChips[0].className, /is-verified/);

  if (bulk._loraCatalog.popoverEl.hidden) uniformChips[0].click();
  assert.equal(bulk._loraCatalog.quickAddBtn.disabled, false);
  bulk._loraCatalog.quickAddBtn.click();
  await flush();

  assert.equal(editor.state.boxes[1].lora_overrides?.[0]?.name, 'h3_seam_continuity_lora_v1.safetensors');
  assert.equal(editor.state.boxes[2].lora_overrides?.[0]?.name, 'h3_seam_continuity_lora_v1.safetensors');
  assert.equal(editor.state.boxes[3].lora_overrides, undefined, 'Imported clip must be skipped');
  editor.destroy();
});

test('Bulk Inspector quick-add preserves distinct stacks on mixed selection, skips clips already containing target, ignores repeated clicks, and keeps explicit Replace separate', async () => {
  const weights = [
    {
      filename: 'h3_seam_continuity_lora_v1.safetensors',
      kind: 'dit_lora',
      storage: 'bundled',
      available: true,
      sha256_verified: true,
      size_bytes: 2528872,
      sha256: 'b354ea6c5ead0e6a4d1b160fd0e88bb1ddc728729d3c47a2a52bb51468f5c976',
      compatible_nodes: ['H3C_ContinuationModel', 'H3C_ClipLoraRouter'],
    },
  ];
  const doc = {
    version: 1,
    prompt: '',
    boxes: [
      {
        id: 'b1',
        frames: 73,
        cut: true,
        prompt: 'Clip 1',
        seed: 1,
        lora_overrides: [{ name: 'style_a.safetensors', strength_model: 0.5, strength_clip: 0.3, enabled: true }],
      },
      {
        id: 'b2',
        frames: 68,
        cut: false,
        prompt: 'Clip 2',
        seed: 2,
        lora_overrides: [{ name: 'h3_seam_continuity_lora_v1.safetensors', strength_model: 0.65, enabled: true }],
      },
      {
        id: 'b3',
        frames: 68,
        cut: false,
        prompt: 'Clip 3',
        seed: 3,
        lora_overrides: [{ name: 'style_b.safetensors', strength_model: 0.8, enabled: false }],
      },
      { id: 'imp', frames: 72, cut: true, imported: true, imported_frames: 72, prompt: 'Imported', seed: 4 },
    ],
  };

  const installedLoras = [
    'style_a.safetensors',
    'style_b.safetensors',
    'h3_seam_continuity_lora_v1.safetensors',
  ];
  const { editor } = makeHistoryEditor(doc, {
    continuityWeights: () => weights,
    listLoras: async () => installedLoras,
  });
  editor.loraChoices = null;
  await editor.ensureLorasLoaded({ force: true });
  editor.setSelectedIds(['b1', 'b2', 'b3', 'imp']);

  const bulk = editor.bulkInspector;
  assert.equal(bulk.loraMixedRow.hidden, false);
  const seamChip = findAll(bulk.loraCatalogEl, (n) => n.tagName === 'BUTTON' && n.classList?.contains?.('h3ct-lora-weight-chip'))[0];
  assert.equal(seamChip.textContent, 'Seam LoRA: Verified · Router');

  // 1. Quick-add on mixed selection: preserves each eligible clip's existing stack and skips b2 (already has target) + imp.
  seamChip.click();
  assert.equal(bulk._loraCatalog.quickAddBtn.disabled, false);
  bulk._loraCatalog.quickAddBtn.click();
  await flush();

  assert.deepEqual(editor.state.boxes[0].lora_overrides, [
    { name: 'style_a.safetensors', strength_model: 0.5, strength_clip: 0.3, enabled: true },
    { name: 'h3_seam_continuity_lora_v1.safetensors', strength_model: 1.0, enabled: true },
  ]);
  assert.deepEqual(editor.state.boxes[1].lora_overrides, [
    { name: 'h3_seam_continuity_lora_v1.safetensors', strength_model: 0.65, enabled: true },
  ]);
  assert.deepEqual(editor.state.boxes[2].lora_overrides, [
    { name: 'style_b.safetensors', strength_model: 0.8, enabled: false },
    { name: 'h3_seam_continuity_lora_v1.safetensors', strength_model: 1.0, enabled: true },
  ]);
  assert.equal(editor.state.boxes[3].lora_overrides, undefined);

  // 2. Repeated click on Add to selected clips does not duplicate Seam LoRA on any clip.
  const beforeRepeat = JSON.stringify(editor.state.boxes.map((b) => b.lora_overrides ?? null));
  seamChip.click();
  bulk._loraCatalog.quickAddBtn.click();
  await flush();
  assert.equal(JSON.stringify(editor.state.boxes.map((b) => b.lora_overrides ?? null)), beforeRepeat);
  assert.match(bulk.noticeEl.textContent, /already on all eligible selected clips/i);

  // 3. Explicit Replace action (Add shared LoRA) remains separate and replaces every eligible clip's stack.
  assert.equal(bulk.loraMixedRow.hidden, false);
  bulk.loraReplaceBtn.click();
  await flush();
  assert.deepEqual(editor.state.boxes[0].lora_overrides, [{ name: 'style_a.safetensors', strength_model: 1.0, enabled: true }]);
  assert.deepEqual(editor.state.boxes[1].lora_overrides, [{ name: 'style_a.safetensors', strength_model: 1.0, enabled: true }]);
  assert.deepEqual(editor.state.boxes[2].lora_overrides, [{ name: 'style_a.safetensors', strength_model: 1.0, enabled: true }]);
  assert.equal(editor.state.boxes[3].lora_overrides, undefined);
  editor.destroy();
});

test('BulkInspector color label section supports bulk assign, mixed-state feedback, clear, Paste Attributes, and read-only locking', () => {
  setupDom();
  const doc = makeFiveClipDoc();
  doc.boxes[0].color = '#4EA1F3';
  doc.boxes[1].color = '#E0605A';

  assert.ok(ATTRIBUTE_GROUPS.some((g) => g.id === 'color'), 'ATTRIBUTE_GROUPS must include color');
  const attrs = extractClipAttributes(doc, 0);
  assert.equal(attrs.color, '#4EA1F3');

  // Paste Attributes applies color when 'color' group is selected
  const pasteRes = applyPasteAttributes(doc, [2, 3], attrs, ['color'], 39);
  assert.equal(pasteRes.changed, true);
  assert.equal(doc.boxes[2].color, '#4EA1F3');
  assert.equal(doc.boxes[3].color, '#4EA1F3');

  // applyBulkColor sets and clears cleanly
  const clearRes = applyBulkColor(doc, [2, 3], '');
  assert.equal(clearRes.changed, true);
  assert.equal(doc.boxes[2].color, undefined);
  assert.equal(doc.boxes[3].color, undefined);

  const { editor } = makeHistoryEditor(doc);
  try {
    // Mixed selection: b1 (#4EA1F3) + b2 (#E0605A)
    editor.setSelectedIds(['b1', 'b2']);
    const bi = editor.bulkInspector;
    assert.equal(bi.colorStatusEl.textContent, 'Mixed colors');
    assert.equal(bi.colorStatusEl.classList.contains('is-mixed'), true);
    assert.equal(bi.colorSwatches.every((s) => s.getAttribute('aria-pressed') === 'false'), true);
    assert.equal(bi.colorClearBtn.disabled, false);

    // Click Green swatch -> both clips become Green, mixed state clears
    const greenSwatch = bi.colorSwatches.find((s) => s.dataset.bulkColor === '#52C48A');
    assert.ok(greenSwatch);
    greenSwatch.click();
    assert.equal(editor.state.boxes[0].color, '#52C48A');
    assert.equal(editor.state.boxes[1].color, '#52C48A');
    assert.equal(greenSwatch.getAttribute('aria-pressed'), 'true');
    assert.equal(bi.colorStatusEl.textContent, 'Green');
    assert.equal(bi.colorStatusEl.classList.contains('is-mixed'), false);

    // Click Clear -> both clips clear color and Clear button disables
    bi.colorClearBtn.click();
    assert.equal(editor.state.boxes[0].color, undefined);
    assert.equal(editor.state.boxes[1].color, undefined);
    assert.equal(bi.colorStatusEl.textContent, 'None');
    assert.equal(bi.colorClearBtn.disabled, true);

    // Read-only mode disables all bulk color controls
    editor.state.requires = ['future-feature-1'];
    editor.render();
    assert.equal(bi.colorSwatches.every((s) => s.disabled === true), true);
    assert.equal(bi.colorClearBtn.disabled, true);
    greenSwatch.click();
    assert.equal(editor.state.boxes[0].color, undefined);
  } finally {
    editor.destroy();
  }
});

test('Studio.renderNavigation() syncs inspectorTitle and focusContext for multi-clip selection and restores single-clip or non-clip target labels', () => {
  const { editor } = makeHistoryEditor(makeFiveClipDoc());
  editor.state.boxes[1].patches = [{ id: 'p1', kind: 'chunk' }];

  const savedGlobals = {
    docAdd: document.addEventListener,
    docRemove: document.removeEventListener,
    window: globalThis.window,
    innerWidth: globalThis.innerWidth,
    innerHeight: globalThis.innerHeight,
    addEventListener: globalThis.addEventListener,
    removeEventListener: globalThis.removeEventListener,
    matchMedia: globalThis.matchMedia,
    MutationObserver: globalThis.MutationObserver,
    localStorage: globalThis.localStorage,
  };
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  globalThis.window ??= globalThis;
  globalThis.innerWidth ??= 1440;
  globalThis.innerHeight ??= 900;
  globalThis.addEventListener ??= () => {};
  globalThis.removeEventListener ??= () => {};
  globalThis.matchMedia ??= () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
  globalThis.localStorage ??= { getItem: () => null, setItem() {} };

  const studio = new Studio();
  studio.host = {
    editor,
    watch: () => null,
    capabilities: () => ({}),
    timelineSize: () => null,
  };
  studio.syncCapabilities = () => {};
  studio.syncStarterCta = () => {};
  studio.syncSizeMatchNotice = () => {};
  studio.renderMobile = () => {};
  studio.syncStageMaskPreview = () => {};
  studio._syncLivePip = () => {};
  studio.patchInspector = { show() {} };

  try {
    // 1. Single clip selected -> Clip 2 / Selected clip 2
    editor.select(1);
    studio.inspectorTarget = { kind: 'clip', box: 'b2' };
    studio.renderNavigation();
    assert.equal(studio.inspectorTitle.textContent, 'Clip 2');
    assert.equal(studio.focusContext.textContent, 'Selected clip 2');

    // 2. Multi-clip selection (2 clips) -> "2 clips selected"
    editor.setSelectedIds(['b2', 'b3']);
    studio.renderNavigation();
    assert.equal(studio.inspectorTitle.textContent, '2 clips selected');
    assert.equal(studio.focusContext.textContent, '2 clips selected');

    // 3. Expanding selection to 3 clips -> "3 clips selected"
    editor.setSelectedIds(['b2', 'b3', 'b4']);
    studio.renderNavigation();
    assert.equal(studio.inspectorTitle.textContent, '3 clips selected');
    assert.equal(studio.focusContext.textContent, '3 clips selected');

    // 4. Switching to non-clip targets while multi-clip selection exists preserves non-clip target labels
    studio.inspectorTarget = { kind: 'audio', slot: 'audio1' };
    studio.renderNavigation();
    assert.equal(studio.inspectorTitle.textContent, 'Audio @audio1');
    assert.equal(studio.focusContext.textContent, 'Selected clip 2');

    studio.inspectorTarget = { kind: 'overlap' };
    studio.renderNavigation();
    assert.equal(studio.inspectorTitle.textContent, 'Overlap');
    assert.equal(studio.focusContext.textContent, 'Selected clip 2');

    studio.inspectorTarget = { kind: 'text' };
    studio.renderNavigation();
    assert.equal(studio.inspectorTitle.textContent, 'Timed text');
    assert.equal(studio.focusContext.textContent, 'Selected clip 2');

    studio.inspectorTarget = { kind: 'patch', boxId: 'b2', patchId: 'p1' };
    studio.renderNavigation();
    assert.equal(studio.inspectorTitle.textContent, 'Clip 2 · Chunk patch');
    assert.equal(studio.focusContext.textContent, 'Selected clip 2');

    // 5. Returning to clip target shows bulk label again, and clearing multi-clip selection restores single clip label
    studio.inspectorTarget = { kind: 'clip', box: 'b2' };
    studio.renderNavigation();
    assert.equal(studio.inspectorTitle.textContent, '3 clips selected');
    assert.equal(studio.focusContext.textContent, '3 clips selected');

    editor.bulkInspector.clearBtn.click();
    studio.renderNavigation();
    assert.equal(editor.selectedIds.size, 1);
    assert.equal(studio.inspectorTitle.textContent, 'Clip 2');
    assert.equal(studio.focusContext.textContent, 'Selected clip 2');
  } finally {
    document.addEventListener = savedGlobals.docAdd;
    document.removeEventListener = savedGlobals.docRemove;
    globalThis.window = savedGlobals.window;
    globalThis.innerWidth = savedGlobals.innerWidth;
    globalThis.innerHeight = savedGlobals.innerHeight;
    globalThis.addEventListener = savedGlobals.addEventListener;
    globalThis.removeEventListener = savedGlobals.removeEventListener;
    globalThis.matchMedia = savedGlobals.matchMedia;
    globalThis.MutationObserver = savedGlobals.MutationObserver;
    globalThis.localStorage = savedGlobals.localStorage;
  }
});

test('BulkInspector displays Speed & reverse common/Mixed states, applies edits in one undo step, rejects invalid custom speed, and skips freeze clips', () => {
  const doc = {
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'b1', frames: 73, exact: true, prompt: 'Clip 1' },
      { id: 'b2', frames: 73, exact: true, cut: true, speed: 2, reverse: true, audio_pitch_preserve: false, prompt: 'Clip 2' },
      { id: 'b3', frames: 73, exact: true, cut: true, prompt: 'Clip 3' },
      { id: 'b4', frames: 73, exact: true, cut: true, freeze: { source_take: 'T1', source_frame: 0, frames: 24 }, prompt: 'Freeze clip' },
    ],
  };
  const { editor, history } = makeHistoryEditor(doc);

  // 1. Mixed selection (b1 normal + b2 2x rev varispeed)
  editor.setSelectedIds(['b1', 'b2']);
  assert.equal(editor.bulkInspector.retimeSpeedSelect.value, '__h3c_mixed__');
  assert.equal(editor.bulkInspector.retimeSpeedInput.value, '');
  assert.equal(editor.bulkInspector.retimeSpeedInput.placeholder, 'Mixed');
  assert.equal(editor.bulkInspector.retimeReverseInput.indeterminate, true);
  assert.equal(editor.bulkInspector.retimePitchInput.disabled, false);
  assert.equal(editor.bulkInspector.retimePitchInput.indeterminate, true);
  assert.equal(editor.bulkInspector.retimeResetBtn.disabled, false);

  // Invalid custom speed reverts to Mixed without mutating state or adding undo entries
  const entriesBeforeInvalid = history.entries.length;
  for (const invalid of ['', '0', '-1', 'NaN']) {
    editor.bulkInspector.retimeSpeedInput.value = invalid;
    editor.bulkInspector.retimeSpeedInput.fire('change');
    assert.equal(editor.state.boxes[0].speed, undefined);
    assert.equal(editor.state.boxes[1].speed, 2);
    assert.equal(editor.bulkInspector.retimeSpeedInput.value, '');
    assert.equal(editor.bulkInspector.retimeSpeedInput.placeholder, 'Mixed');
  }
  assert.equal(history.entries.length, entriesBeforeInvalid);

  // 2. Select non-freeze + freeze clips (b1, b3, b4) and apply 1.5x speed in one undo step
  editor.setSelectedIds(['b1', 'b3', 'b4']);
  assert.equal(editor.bulkInspector.retimeSpeedSelect.value, '1');
  assert.equal(editor.bulkInspector.retimeSpeedInput.value, '1');
  assert.equal(editor.bulkInspector.retimePitchInput.disabled, true, 'Preserve pitch disabled when all eligible clips are 1x');
  assert.equal(editor.bulkInspector.retimeHint.hidden, false);
  assert.match(editor.bulkInspector.retimeHint.textContent, /1 freeze-frame clip will be skipped/);

  editor.bulkInspector.retimeSpeedSelect.value = '1.5';
  editor.bulkInspector.retimeSpeedSelect.fire('change');
  assert.equal(editor.state.boxes[0].speed, 1.5);
  assert.equal(editor.state.boxes[2].speed, 1.5);
  assert.equal(editor.state.boxes[3].speed, undefined, 'Freeze clip must not be retimed');
  assert.match(editor.bulkInspector.noticeEl.textContent, /Skipped 1 freeze-frame clip for speed & reverse/);
  assert.equal(editor.bulkInspector.retimePitchInput.disabled, false);
  assert.equal(editor.bulkInspector.retimePitchInput.checked, true);

  // Toggle Preserve pitch off & Reverse on
  editor.bulkInspector.retimePitchInput.checked = false;
  editor.bulkInspector.retimePitchInput.fire('change');
  assert.equal(editor.state.boxes[0].audio_pitch_preserve, false);
  assert.equal(editor.state.boxes[2].audio_pitch_preserve, false);
  assert.equal(editor.state.boxes[3].audio_pitch_preserve, undefined);

  editor.bulkInspector.retimeReverseInput.checked = true;
  editor.bulkInspector.retimeReverseInput.fire('change');
  assert.equal(editor.state.boxes[0].reverse, true);
  assert.equal(editor.state.boxes[2].reverse, true);
  assert.equal(editor.state.boxes[3].reverse, undefined);

  // Returning speed to 1 via Enter clears audio_pitch_preserve automatically
  editor.bulkInspector.retimeSpeedInput.value = '1';
  editor.bulkInspector.retimeSpeedInput.dispatchEvent({
    type: 'keydown',
    key: 'Enter',
    preventDefault() {},
    stopPropagation() {},
  });
  assert.equal(editor.state.boxes[0].speed, undefined);
  assert.equal(editor.state.boxes[0].audio_pitch_preserve, undefined);
  assert.equal(editor.state.boxes[2].speed, undefined);
  assert.equal(editor.state.boxes[2].audio_pitch_preserve, undefined);
  assert.equal(editor.state.boxes[0].reverse, true);

  // Single undo restores 1.5x + varispeed on both b1 and b3 together
  assert.equal(history.undo(), true);
  assert.equal(editor.state.boxes[0].speed, 1.5);
  assert.equal(editor.state.boxes[0].audio_pitch_preserve, false);
  assert.equal(editor.state.boxes[2].speed, 1.5);
  assert.equal(editor.state.boxes[2].audio_pitch_preserve, false);

  // Reset retime button clears speed, reverse, and pitch_preserve on eligible clips in one undo step
  editor.bulkInspector.retimeResetBtn.click();
  assert.equal(editor.state.boxes[0].speed, undefined);
  assert.equal(editor.state.boxes[0].reverse, undefined);
  assert.equal(editor.state.boxes[0].audio_pitch_preserve, undefined);
  assert.equal(editor.state.boxes[2].speed, undefined);
  assert.equal(editor.state.boxes[2].reverse, undefined);
  assert.equal(editor.state.boxes[2].audio_pitch_preserve, undefined);
  assert.equal(history.undo(), true);
  assert.equal(editor.state.boxes[0].speed, 1.5);
  assert.equal(editor.state.boxes[2].speed, 1.5);
});

test('Copy Attributes and Paste Attributes include Speed & reverse preview, apply retiming, skip freeze clips, and reconcile markers once', async () => {
  const retimeGroup = ATTRIBUTE_GROUPS.find((g) => g.id === 'retime');
  assert.ok(retimeGroup, 'ATTRIBUTE_GROUPS includes retime');
  assert.equal(retimeGroup.label, 'Speed & reverse');

  const doc = {
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'b1', frames: 96, exact: true, speed: 2, reverse: true, audio_pitch_preserve: false, prompt: 'Source retimed' },
      { id: 'b2', frames: 96, exact: true, cut: true, prompt: 'Target 1' },
      { id: 'b3', frames: 96, exact: true, cut: true, prompt: 'Target 2' },
      { id: 'b4', frames: 96, exact: true, cut: true, freeze: { source_take: 'T1', source_frame: 0, frames: 24 }, prompt: 'Freeze' },
      { id: 'b5', frames: 96, exact: true, cut: true, prompt: 'After targets' },
    ],
    markers: [
      // Marker sits at start of b5: b1(48) + b2(96) + b3(96) + b4(24) = 264
      { id: 'm1', frame: 264, label: 'At b5', color: 'amber' },
    ],
  };
  const { editor, history } = makeHistoryEditor(doc);

  // Extract & preview strings
  const attrs = extractClipAttributes(editor.state, 0);
  assert.equal(attrs.speed, 2);
  assert.equal(attrs.reverse, true);
  assert.equal(attrs.audio_pitch_preserve, false);
  assert.equal(describeAttributePreview('retime', attrs), '2× · Reverse · Varispeed');
  assert.equal(describeAttributePreview('retime', { speed: 1, reverse: false, audio_pitch_preserve: true }), '1× (normal)');
  assert.equal(describeAttributePreview('retime', { speed: 1.5, reverse: false, audio_pitch_preserve: true }), '1.5× · Preserve pitch');
  assert.equal(describeAttributePreview('retime', { speed: 1, reverse: true, audio_pitch_preserve: true }), '1× · Reverse');

  // Copy attributes from Clip 1
  editor.select(0);
  editor.copyAttributes();
  assert.equal(editor.attributeClipboard.speed, 2);

  // Open Paste Attributes dialog and verify Speed & reverse item + preview
  const dialogPromise = openPasteAttributesDialog({
    clipboard: editor.attributeClipboard,
    targetCount: 3,
    mount: document.body,
  });
  const dialog = document.body.children.find((n) => n.tagName === 'DIALOG');
  assert.ok(dialog, 'Paste Attributes dialog rendered');
  const retimeCb = findAll(dialog, (n) => n.tagName === 'INPUT' && n.dataset?.group === 'retime')[0];
  assert.ok(retimeCb, 'Paste Attributes dialog has retime checkbox');
  assert.equal(retimeCb.checked, true);
  const retimeRowText = retimeCb.parentNode.textContent;
  assert.match(retimeRowText, /Speed & reverse/);
  assert.match(retimeRowText, /2× · Reverse · Varispeed/);

  // Uncheck everything except retime and click Paste Attributes
  for (const cb of findAll(dialog, (n) => n.tagName === 'INPUT' && n.dataset?.group)) {
    if (cb.dataset.group !== 'retime') {
      cb.checked = false;
      cb.fire('change');
    }
  }
  const pasteBtn = findAll(dialog, (n) => n.tagName === 'BUTTON' && n.textContent === 'Paste Attributes')[0];
  pasteBtn.click();
  const dialogRes = await dialogPromise;
  assert.deepEqual(dialogRes, { action: 'paste', groups: ['retime'] });

  // Paste onto b2, b3, and freeze b4
  editor.setSelectedIds(['b2', 'b3', 'b4']);
  const changed = await editor.pasteAttributes({ groups: ['retime'], skipDialog: true });
  assert.equal(changed, true);
  assert.equal(editor.state.boxes[1].speed, 2);
  assert.equal(editor.state.boxes[1].reverse, true);
  assert.equal(editor.state.boxes[1].audio_pitch_preserve, false);
  assert.equal(editor.state.boxes[2].speed, 2);
  assert.equal(editor.state.boxes[2].reverse, true);
  assert.equal(editor.state.boxes[2].audio_pitch_preserve, false);
  assert.equal(editor.state.boxes[3].speed, undefined, 'Freeze clip skipped on paste');
  assert.equal(editor.state.boxes[3].reverse, undefined);
  assert.match(editor.bulkInspector.noticeEl.textContent, /Skipped 1 freeze-frame clip for speed & reverse/);

  // Marker at start of b5 reconciled accurately in one pass: b1(48) + b2(48) + b3(48) + b4(24) = 168
  assert.equal(editor.state.markers[0].frame, 168);

  // Single undo restores b2, b3, and marker frame
  assert.equal(history.undo(), true);
  assert.equal(editor.state.boxes[1].speed, undefined);
  assert.equal(editor.state.boxes[2].speed, undefined);
  assert.equal(editor.state.markers[0].frame, 264);

  // applyBulkRetime direct check: invalid speed is rejected cleanly
  const badRes = applyBulkRetime(editor.state, [1, 2], { speed: 0 });
  assert.deepEqual(badRes, { changed: false, skippedFreeze: 0 });
  assert.equal(editor.state.boxes[1].speed, undefined);
});

test('BulkInspector clears or rejects focused Custom speed draft when selection changes', () => {
  const doc = {
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'b1', frames: 73, exact: true, prompt: 'Clip 1' },
      { id: 'b2', frames: 73, exact: true, cut: true, prompt: 'Clip 2' },
      { id: 'b3', frames: 73, exact: true, cut: true, speed: 2, prompt: 'Clip 3' },
      { id: 'b4', frames: 73, exact: true, cut: true, speed: 2, prompt: 'Clip 4' },
    ],
  };
  const { editor, history } = makeHistoryEditor(doc);
  const input = editor.bulkInspector.retimeSpeedInput;

  // 1. Focused dirty draft is preserved on same-selection rerender
  editor.setSelectedIds(['b1', 'b2']);
  input.focus();
  assert.equal(document.activeElement, input);
  input.value = '1.75';
  editor.bulkInspector.render();
  assert.equal(input.value, '1.75', 'Same-selection rerender preserves focused dirty draft');

  // 2. Selection changes while input remains focused -> rerender clears stale draft
  const entriesBeforeSwitch = history.entries.length;
  editor.setSelectedIds(['b3', 'b4']);
  assert.equal(document.activeElement, input, 'Input remained focused across selection change');
  assert.equal(input.value, '2', 'Selection change clears stale 1.75 draft and syncs new selection speed');
  assert.equal(input.dataset.h3cCommittedSelectionIds, JSON.stringify(['b3', 'b4']));
  input.fire('change');
  assert.equal(editor.state.boxes[2].speed, 2, 'b3 must not receive stale 1.75 draft');
  assert.equal(editor.state.boxes[3].speed, 2, 'b4 must not receive stale 1.75 draft');
  assert.equal(history.entries.length, entriesBeforeSwitch, 'No undo entry written for cleared stale draft');

  // 3. Selection mutates before rerender while input has a dirty draft -> commit rejects stale draft
  input.value = '0.5';
  editor.selectedIds = new Set(['b1', 'b2']);
  input.dispatchEvent({
    type: 'keydown',
    key: 'Enter',
    preventDefault() {},
    stopPropagation() {},
  });
  assert.equal(editor.state.boxes[0].speed, undefined, 'b1 must not receive draft entered for b3/b4');
  assert.equal(editor.state.boxes[1].speed, undefined, 'b2 must not receive draft entered for b3/b4');
  assert.equal(input.value, '1', 'Rejected commit resets input to current selection committed speed');
  assert.equal(input.dataset.h3cCommittedSelectionIds, JSON.stringify(['b1', 'b2']));
  assert.equal(history.entries.length, entriesBeforeSwitch, 'Rejected cross-selection commit adds no undo entry');

  // 4. Typing a fresh draft for the current selection commits normally
  input.value = '1.25';
  input.dispatchEvent({
    type: 'keydown',
    key: 'Enter',
    preventDefault() {},
    stopPropagation() {},
  });
  assert.equal(editor.state.boxes[0].speed, 1.25);
  assert.equal(editor.state.boxes[1].speed, 1.25);
  assert.equal(editor.state.boxes[2].speed, 2);
  assert.equal(editor.state.boxes[3].speed, 2);
});

test('BulkInspector.destroy tears down _loraCatalog listeners/timers and moodboardBar once, idempotently, and null-safely', async (t) => {
  const weights = [
    {
      filename: 'h3_seam_continuity_lora_v1.safetensors',
      kind: 'dit_lora',
      storage: 'bundled',
      available: true,
      sha256_verified: true,
      size_bytes: 2528872,
      sha256: 'b354ea6c5ead0e6a4d1b160fd0e88bb1ddc728729d3c47a2a52bb51468f5c976',
      compatible_nodes: ['H3C_ContinuationModel', 'H3C_ClipLoraRouter'],
    },
  ];
  const doc = {
    version: 1,
    prompt: '',
    boxes: [
      { id: 'b1', frames: 73, cut: true, prompt: 'Clip 1', seed: 1 },
      { id: 'b2', frames: 68, cut: false, prompt: 'Clip 2', seed: 2 },
    ],
  };

  const { editor } = makeHistoryEditor(doc, {
    continuityWeights: () => weights,
    listLoras: async () => ['h3_seam_continuity_lora_v1.safetensors'],
  });

  // Track capture-phase document listeners registered by the Continuity Weights popover.
  const activeDocListeners = [];
  document.addEventListener = (type, listener, options) => {
    activeDocListeners.push({ type, listener, capture: Boolean(options) });
  };
  document.removeEventListener = (type, listener, options) => {
    const capture = Boolean(options);
    const idx = activeDocListeners.findIndex(
      (entry) => entry.type === type && entry.listener === listener && entry.capture === capture,
    );
    if (idx !== -1) activeDocListeners.splice(idx, 1);
  };

  // Track feedback timers scheduled and cleared by _loraCatalog.
  const origSetTimeout = globalThis.setTimeout;
  const origClearTimeout = globalThis.clearTimeout;
  const feedbackTimers = new Set();
  const clearedTimers = new Set();
  globalThis.setTimeout = (fn, delay, ...args) => {
    const handle = origSetTimeout(fn, delay, ...args);
    if (delay === 2400) feedbackTimers.add(handle);
    return handle;
  };
  globalThis.clearTimeout = (handle) => {
    if (feedbackTimers.has(handle)) {
      clearedTimers.add(handle);
      feedbackTimers.delete(handle);
    }
    return origClearTimeout(handle);
  };
  t.after(() => {
    for (const handle of feedbackTimers) origClearTimeout(handle);
    globalThis.setTimeout = origSetTimeout;
    globalThis.clearTimeout = origClearTimeout;
  });

  editor.loraChoices = ['h3_seam_continuity_lora_v1.safetensors'];
  editor.setSelectedIds(['b1', 'b2']);
  const bulk = editor.bulkInspector;

  // Open Continuity Weights popover -> attaches capture-phase pointerdown and keydown listeners on document.
  const chips = findAll(bulk.loraCatalogEl, (n) => n.tagName === 'BUTTON' && n.classList?.contains?.('h3ct-lora-weight-chip'));
  assert.equal(chips.length, 1);
  chips[0].click();
  assert.equal(bulk._loraCatalog.popoverEl.hidden, false);
  assert.equal(bulk._loraCatalog.getOpenFilename(), 'h3_seam_continuity_lora_v1.safetensors');
  assert.equal(activeDocListeners.filter((e) => e.type === 'pointerdown' && e.capture).length, 1);
  assert.equal(activeDocListeners.filter((e) => e.type === 'keydown' && e.capture).length, 1);

  // Trigger copy feedback -> schedules 2400ms feedbackTimer and reveals copyFeedbackEl.
  bulk._loraCatalog.copyPathBtn.click();
  await flush();
  assert.equal(bulk._loraCatalog.copyFeedbackEl.hidden, false);
  assert.equal(feedbackTimers.size, 1);

  // Spy on bulkInspector.destroy and moodboardBar.destroy to verify single invocation from TimelineEditor.destroy.
  let bulkDestroyCalls = 0;
  const origBulkDestroy = bulk.destroy.bind(bulk);
  bulk.destroy = () => {
    bulkDestroyCalls += 1;
    origBulkDestroy();
  };
  let moodboardDestroyCalls = 0;
  const origMoodboardDestroy = bulk.moodboardBar.destroy.bind(bulk.moodboardBar);
  bulk.moodboardBar.destroy = () => {
    moodboardDestroyCalls += 1;
    origMoodboardDestroy();
  };

  editor.destroy();

  assert.equal(bulkDestroyCalls, 1, 'TimelineEditor.destroy must invoke bulkInspector.destroy once');
  assert.equal(moodboardDestroyCalls, 1, 'BulkInspector.destroy must tear down moodboardBar');
  assert.equal(bulk._loraCatalog.popoverEl.hidden, true, 'BulkInspector.destroy must close _loraCatalog popover');
  assert.equal(bulk._loraCatalog.getOpenFilename(), null);
  assert.equal(activeDocListeners.length, 0, 'BulkInspector.destroy must detach document pointerdown/keydown listeners');
  assert.equal(feedbackTimers.size, 0, 'BulkInspector.destroy must clear active feedbackTimer');
  assert.equal(clearedTimers.size, 1);
  assert.equal(bulk._loraCatalog.copyFeedbackEl.hidden, true);
  assert.equal(bulk._loraCatalog.copyFeedbackEl.textContent, '');

  // Repeated destroy calls stay idempotent when no popover is open.
  assert.doesNotThrow(() => origBulkDestroy());
  assert.equal(activeDocListeners.length, 0);

  // Null/undefined sub-resources remain safe to destroy.
  const savedCatalog = bulk._loraCatalog;
  const savedMoodboard = bulk.moodboardBar;
  bulk._loraCatalog = null;
  bulk.moodboardBar = undefined;
  assert.doesNotThrow(() => origBulkDestroy());
  bulk._loraCatalog = savedCatalog;
  bulk.moodboardBar = savedMoodboard;
});

