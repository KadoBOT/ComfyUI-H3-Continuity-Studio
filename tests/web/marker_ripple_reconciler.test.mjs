import assert from 'node:assert/strict';
import test from 'node:test';
import { installDom, findAll } from './fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs?v=796ef0204613';
import * as tracks from '../../web/h3c_tracks.mjs?v=f03e4eec6bae';
import { TimelineEditor } from '../../web/h3c_timeline_editor.mjs?v=0969b17e8a26';
import { ExpandedTimeline } from '../../web/h3c_expanded_timeline.mjs?v=6b3c3e379844';
import { Studio } from '../../web/h3c_studio.mjs?v=1f6abf45e03e';
import { splitBox } from '../../web/h3c_shot_split.mjs?v=45f157c8fdf9';
import { importVideoBatch } from '../../web/h3c_video_import.mjs?v=84a1477bf77b';
import { applyPasteAttributes, applyBulkFrames, applyBulkExact, applyBulkJoin } from '../../web/h3c_bulk_inspector.mjs?v=4b6efd2827b4';
import { buildMarkerIndexEntries } from '../../web/h3c_timeline_index.mjs?v=f06cd6bb9030';
import { StillPromptPreparation } from '../../web/h3c_still_prompt_preparation.mjs?v=64e47611fb54';


function setupDom() {
  installDom();
  globalThis.matchMedia ??= () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.localStorage ??= { getItem: () => null, setItem() {}, removeItem() {} };
  globalThis.MutationObserver ??= class { observe() {} disconnect() {} takeRecords() { return []; } };
  globalThis.ResizeObserver ??= class { observe() {} disconnect() {} unobserve() {} };
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  document.querySelector ??= () => null;
  document.querySelectorAll ??= () => [];
  globalThis.window ??= globalThis;
  globalThis.innerWidth ??= 1280;
  globalThis.innerHeight ??= 800;
  window.addEventListener ??= () => {};
  window.removeEventListener ??= () => {};
  const body = document.createElement('body');
  document.body = body;
  document.documentElement = document.createElement('html');
  const proto = Object.getPrototypeOf(body);
  proto.showModal ??= function showModal() { this.open = true; };
  proto.close ??= function close() { this.open = false; };
  proto.insertBefore ??= function insertBefore(node, ref) {
    if (node.parentNode) node.remove();
    node.parentNode = this;
    const idx = ref ? this.children.indexOf(ref) : -1;
    if (idx >= 0) this.children.splice(idx, 0, node);
    else this.children.push(node);
    return node;
  };
  proto.focus ??= function focus() { document.activeElement = this; };
  proto.blur ??= function blur() { if (document.activeElement === this) document.activeElement = document.body; };
  proto.select ??= function select() {};
  proto.scrollIntoView ??= function scrollIntoView(opts) { this._lastScrollIntoView = opts; };
  proto.getBoundingClientRect ??= () => ({ left: 0, top: 0, right: 1200, bottom: 120, width: 1200, height: 120 });
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
  proto.querySelectorAll ??= function querySelectorAll(selector) {
    if (selector === 'button') return findAll(this, (n) => n.tagName === 'BUTTON');
    return [];
  };
  proto.querySelector ??= () => null;
  proto.matches = function matches(selector) {
    const tag = this.tagName?.toLowerCase() ?? '';
    return selector.split(',').some((raw) => {
      const s = raw.trim();
      if (!s) return false;
      if (s === tag) return true;
      if (s.startsWith('.') && this.classList?.contains(s.slice(1))) return true;
      return false;
    });
  };
  proto.closest = function closest(selector) {
    for (let cur = this; cur; cur = cur.parentNode) {
      if (cur.matches?.(selector)) return cur;
    }
    return null;
  };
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

function makeThreeClipState(markers = []) {
  // Clip 1: [0, 39) (fresh 39f), Clip 2: [39, 73) (continue 34f), Clip 3: [73, 107) (continue 34f), total = 107
  return model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Test sequence',
    boxes: [
      { id: 'b1', frames: 39, prompt: 'Shot 1', cut: false, seed: 1, first: '', last: '' },
      { id: 'b2', frames: 34, prompt: 'Shot 2', cut: false, seed: 2, first: '', last: '' },
      { id: 'b3', frames: 34, prompt: 'Shot 3', cut: false, seed: 3, first: '', last: '' },
    ],
    markers,
  }));
}

function makeEditorHost(initialState) {
  let text = model.serialize(initialState);
  const undoStack = [text];
  let cursor = 0;
  let editor = null;
  const host = {
    read: () => text,
    write: (next) => { text = next; },
    context: () => 39,
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    queue: () => {},
    viewUrl: (f) => `/view?file=${encodeURIComponent(f)}`,
    changed: () => {},
    watch: () => ({}),
    runningBox: () => null,
    runningBridge: () => null,
    progress: () => null,
    queueCount: () => 0,
    referenceContext: () => ({}),
    history: { endGroup() {} },
    undoStep: () => {
      if (undoStack[cursor] !== text) {
        undoStack.splice(cursor + 1);
        undoStack.push(text);
        cursor = undoStack.length - 1;
      }
    },
    undo: () => {
      if (cursor <= 0) return false;
      cursor -= 1;
      text = undoStack[cursor];
      editor?.load();
      return true;
    },
    redo: () => {
      if (cursor >= undoStack.length - 1) return false;
      cursor += 1;
      text = undoStack[cursor];
      editor?.load();
      return true;
    },
    historyLength: () => undoStack.length,
    cursor: () => cursor,
  };
  editor = new TimelineEditor(host);
  return { host, editor };
}

test('trimClip left/right shifts downstream markers and clamps trimmed-away markers to surviving clip boundary', () => {
  const state = makeThreeClipState([
    { id: 'm1', frame: 5, label: 'Left edge', color: '#f0b84a' },
    { id: 'm2', frame: 20, label: 'Mid clip 1', color: '#f0b84a' },
    { id: 'm3', frame: 35, label: 'Right edge', color: '#f0b84a' },
    { id: 'm4', frame: 50, label: 'Clip 2 beat', color: '#6ea8fe', notes: 'Hero turns' },
    { id: 'm5', frame: 90, label: 'Clip 3 beat', color: '#7cd4a7' },
  ]);

  // Left-trim Clip 1 by +10 frames -> visible [10, 39) (29f), Clip 2 starts at 29, Clip 3 starts at 63
  model.trimClip(state, 0, { trim_in: 10 });
  assert.deepEqual(
    state.markers.map((m) => [m.id, m.frame]),
    [
      ['m1', 0],   // trimmed away on left -> clamped to Clip 1 start (0)
      ['m2', 10],  // localMedia 20 - trim_in 10 = 10
      ['m3', 25],  // localMedia 35 - trim_in 10 = 25
      ['m4', 40],  // shifted by -10 (29 + 11)
      ['m5', 80],  // shifted by -10 (63 + 17)
    ],
  );

  // Right-trim Clip 1 to trim_out = 25 -> visible [10, 25) (15f), Clip 2 starts at 15, Clip 3 starts at 49
  model.trimClip(state, 0, { trim_out: 25 });
  assert.deepEqual(
    state.markers.map((m) => [m.id, m.frame]),
    [
      ['m1', 0],
      ['m2', 10],
      ['m3', 14],  // trimmed away on right -> clamped to Clip 1 last visible frame (14)
      ['m4', 26],  // shifted by -14 (15 + 11)
      ['m5', 66],  // shifted by -14 (49 + 17)
    ],
  );
  // Notes & schema preserved
  assert.equal(state.markers.find((m) => m.id === 'm4').notes, 'Hero turns');
});

test('removeBox deletes markers inside removed clip, shifts downstream markers, and leaves zero out-of-bounds markers', () => {
  const state = makeThreeClipState([
    { id: 'm1', frame: 12, label: 'Clip 1', color: '#f0b84a' },
    { id: 'm2', frame: 50, label: 'Clip 2', color: '#6ea8fe' },
    { id: 'm3', frame: 85, label: 'Clip 3', color: '#7cd4a7' },
  ]);

  model.removeBox(state, 1, 39);
  assert.deepEqual(
    state.markers.map((m) => [m.id, m.frame]),
    [
      ['m1', 12],
      ['m3', 51], // 85 - 34 = 51
    ],
  );
  const total = model.totalFrames(state);
  assert.ok(state.markers.every((m) => m.frame >= 0 && m.frame < total));

  // Verify serialized JSON also has zero out-of-bounds markers and preserves exact marker shape
  const serialized = JSON.parse(model.serialize(state));
  assert.equal(serialized.markers.length, 2);
  assert.deepEqual(Object.keys(serialized.markers[0]).sort(), ['color', 'frame', 'id', 'label']);
});

test('moveBox moves markers with reordered clips and keeps state.markers sorted by frame', () => {
  const state = makeThreeClipState([
    { id: 'm1', frame: 10, label: 'Clip 1', color: '#f0b84a' },
    { id: 'm2', frame: 50, label: 'Clip 2 (offset 11)', color: '#6ea8fe' },
    { id: 'm3', frame: 80, label: 'Clip 3 (offset 7)', color: '#7cd4a7' },
  ]);

  // Move Clip 2 (index 1) after Clip 3 (index 2)
  model.moveBox(state, 1, +1, 39);
  // New layout: b1 [0, 39), b3 [39, 73), b2 [73, 107)
  assert.deepEqual(
    state.markers.map((m) => [m.id, m.frame]),
    [
      ['m1', 10],
      ['m3', 46], // 39 + 7
      ['m2', 84], // 73 + 11
    ],
  );
});

test('duplicateBox shifts downstream markers by inserted clip duration', () => {
  const state = makeThreeClipState([
    { id: 'm1', frame: 15, label: 'Clip 1', color: '#f0b84a' },
    { id: 'm2', frame: 50, label: 'Clip 2', color: '#6ea8fe' },
  ]);

  model.duplicateBox(state, 0, 39);
  // Copy of b1 becomes continuing clip (cut: false) -> normalized to 34f; b2 starts at 39 + 34 = 73
  const b2Start = tracks.startFrame(state, 'b2', (_, i) => model.visibleFrames(state, i));
  assert.deepEqual(
    state.markers.map((m) => [m.id, m.frame]),
    [
      ['m1', 15],
      ['m2', b2Start + 11],
    ],
  );
});

test('setFrames and setExact shift downstream markers and preserve local offset when baking trim_in', () => {
  const state = makeThreeClipState([
    { id: 'm1', frame: 12, label: 'Clip 1', color: '#f0b84a' },
    { id: 'm2', frame: 50, label: 'Clip 2', color: '#6ea8fe' },
  ]);

  // Shorten Clip 1 from 39 to 22 (17*1 + 5)
  model.setFrames(state, 0, 22, 39);
  assert.deepEqual(
    state.markers.map((m) => [m.id, m.frame]),
    [
      ['m1', 12],
      ['m2', 33], // 22 + 11
    ],
  );

  // Trim Clip 1 left by 5 (visible 17f: [0, 17)), m1 moves to 7, m2 moves to 28 (17 + 11)
  model.trimClip(state, 0, { trim_in: 5 });
  assert.equal(state.markers.find((m) => m.id === 'm1').frame, 7);

  // Now setFrames bakes trim_in into frames: m1 stays at local offset 7, m2 shifts to 39 + 11 = 50
  model.setFrames(state, 0, 39, 39);
  assert.deepEqual(
    state.markers.map((m) => [m.id, m.frame]),
    [
      ['m1', 7],
      ['m2', 50],
    ],
  );

  // setExact on Clip 1 with exact=true then setFrames(30), then exact=false snaps duration and shifts m2
  model.setExact(state, 0, true, 39);
  model.setFrames(state, 0, 30, 39);
  assert.equal(state.markers.find((m) => m.id === 'm2').frame, 30 + 11);
  model.setExact(state, 0, false, 39);
  assert.equal(state.markers.find((m) => m.id === 'm2').frame, model.visibleFrames(state, 0) + 11);
});

test('insertFreezeFrame mid-clip, start, and end keeps markers aligned to exact visual frames', () => {
  const state = makeThreeClipState([
    { id: 'm1', frame: 10, label: 'Before freeze', color: '#f0b84a' },
    { id: 'm2', frame: 30, label: 'After freeze in Clip 1', color: '#6ea8fe' },
    { id: 'm3', frame: 50, label: 'Clip 2', color: '#7cd4a7' },
  ]);

  // Mid-clip freeze at frame 20 for 24 frames
  model.insertFreezeFrame(state, 0, 20, 'take_1', 24);
  assert.deepEqual(
    state.markers.map((m) => [m.id, m.frame]),
    [
      ['m1', 10], // untouched before freeze
      ['m2', 54], // 30 + 24 (moved with right split half)
      ['m3', 74], // 50 + 24 (downstream clip shifted)
    ],
  );

  // Start-of-clip freeze at frame 0 for 12 frames
  model.insertFreezeFrame(state, 0, 0, 'take_1', 12);
  assert.deepEqual(
    state.markers.map((m) => [m.id, m.frame]),
    [
      ['m1', 22], // 10 + 12
      ['m2', 66], // 54 + 12
      ['m3', 86], // 74 + 12
    ],
  );
});

test('branchFromFrame handles both archiveTail=true and archiveTail=false deterministically', () => {
  const sArchive = makeThreeClipState([
    { id: 'm1', frame: 10, label: 'Before branch', color: '#f0b84a' },
    { id: 'm2', frame: 30, label: 'In tail', color: '#6ea8fe' },
    { id: 'm3', frame: 50, label: 'Clip 2', color: '#7cd4a7' },
  ]);
  // Branch Clip 1 at frame 22 (17*1 + 5) with 34f branch clip and archived tail (17f: [22, 39))
  model.branchFromFrame(sArchive, 0, 22, 39, { archiveTail: true, activeTakeCreated: 'take_1', frames: 34 });
  assert.deepEqual(
    sArchive.markers.map((m) => [m.id, m.frame]),
    [
      ['m1', 10], // in left half [0, 22)
      ['m2', 64], // tail starts at 22 + 34 = 56, offset 30 - 22 = 8 -> 64
      ['m3', 84], // Clip 2 starts at 22 + 34 + 17 = 73, offset 11 -> 84
    ],
  );

  const sDiscard = makeThreeClipState([
    { id: 'm1', frame: 10, label: 'Before branch', color: '#f0b84a' },
    { id: 'm2', frame: 30, label: 'Trimmed tail', color: '#6ea8fe' },
    { id: 'm3', frame: 50, label: 'Clip 2', color: '#7cd4a7' },
  ]);
  model.branchFromFrame(sDiscard, 0, 22, 39, { archiveTail: false, frames: 34 });
  assert.deepEqual(
    sDiscard.markers.map((m) => [m.id, m.frame]),
    [
      ['m1', 10],
      ['m2', 21], // trimmed away -> clamped to Clip 1 last surviving frame (21)
      ['m3', 67], // Clip 2 starts at 22 + 34 = 56, offset 11 -> 67
    ],
  );
});

test('slipClip leaves markers unchanged when visible clip boundaries stay unchanged', () => {
  const state = makeThreeClipState([
    { id: 'm1', frame: 10, label: 'Beat 1', color: '#f0b84a' },
    { id: 'm2', frame: 45, label: 'Beat 2', color: '#6ea8fe' },
  ]);
  model.trimClip(state, 0, { trim_in: 5, trim_out: 30 });
  const before = state.markers.map((m) => ({ ...m }));
  model.slipClip(state, 0, 4);
  assert.deepEqual(state.markers, before);
});

test('ripple toggle OFF keeps absolute marker frames while still clamping past shortened sequence end', () => {
  const state = makeThreeClipState([
    { id: 'm1', frame: 20, label: 'Grid 20', color: '#f0b84a' },
    { id: 'm2', frame: 60, label: 'Grid 60', color: '#6ea8fe' },
    { id: 'm3', frame: 100, label: 'Grid 100', color: '#7cd4a7' },
  ]);
  model.setMarkerRipple(state, false);

  // Remove Clip 2 (34f) -> totalFrames drops from 107 to 73 (valid [0, 72])
  model.removeBox(state, 1, 39);
  assert.deepEqual(
    state.markers.map((m) => [m.id, m.frame]),
    [
      ['m1', 20], // unchanged
      ['m2', 60], // unchanged
      ['m3', 72], // clamped to totalFrames - 1 (72)
    ],
  );

  // Trim Clip 1 right by 10f -> totalFrames drops from 73 to 63 (valid [0, 62])
  model.trimClip(state, 0, { trim_out: 29 });
  assert.deepEqual(
    state.markers.map((m) => [m.id, m.frame]),
    [
      ['m1', 20], // unchanged
      ['m2', 60], // unchanged
      ['m3', 62], // clamped to 62
    ],
  );
});

test('multi-track edits (ripple delete, lift delete, move, trimClip) reconcile markers via TrackEditor.mutate', () => {
  setupDom();
  const mtState = model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Multi-track',
    tracks: [
      { id: 'v1', type: 'video', name: 'Video 1' },
      { id: 'v2', type: 'video', name: 'Video 2' },
    ],
    boxes: [
      { id: 'b1', track: 'v1', start: 0, frames: 39, prompt: 'V1-A', cut: true, seed: 1, first: '', last: '' },
      { id: 'b2', track: 'v1', start: 39, frames: 34, prompt: 'V1-B', cut: false, seed: 2, first: '', last: '' },
      { id: 'b3', track: 'v1', start: 73, frames: 34, prompt: 'V1-C', cut: false, seed: 3, first: '', last: '' },
      { id: 'b4', track: 'v2', start: 80, frames: 39, prompt: 'V2-Overlay', cut: true, seed: 4, first: '', last: '' },
    ],
    markers: [
      { id: 'm1', frame: 10, label: 'On V1-A', color: '#f0b84a' },
      { id: 'm2', frame: 50, label: 'On V1-B', color: '#6ea8fe' },
      { id: 'm3', frame: 75, label: 'On V1-C (before V2)', color: '#7cd4a7' },
      { id: 'm4', frame: 95, label: 'On V2-Overlay (top visible)', color: '#ff8a8a' },
    ],
  }));

  const { editor } = makeEditorHost(mtState);
  assert.equal(editor.rippleMarkers, true);
  assert.equal(editor.rippleMarkersButton.getAttribute('aria-pressed'), 'true');

  // Ripple-delete b2 on v1 -> m2 removed, m3 shifts left by 34 (75 -> 41), m4 on v2 stays at 95!
  editor.trackEditor.deleteSelected({ lift: false, ids: ['b2'] });
  assert.deepEqual(
    editor.state.markers.map((m) => [m.id, m.frame]),
    [
      ['m1', 10],
      ['m3', 41],
      ['m4', 95],
    ],
  );

  // Move b4 on v2 by +10 frames -> m4 moves 95 -> 105
  editor.trackEditor.moveGroup(10, ['b4']);
  assert.equal(editor.state.markers.find((m) => m.id === 'm4').frame, 105);

  // Left-trim b1 in tracks mode by +12 -> b1.start advances to 12, m1 (at 10 < 12) clamps to 12
  editor.trackEditor.mutate((s) => {
    model.trimClip(s, 0, { trim_in: 12 });
    return 'b1';
  });
  assert.equal(editor.state.markers.find((m) => m.id === 'm1').frame, 12);

  // Lift-delete b1 -> m1 removed, m3 & m4 stay at exact frames
  editor.trackEditor.deleteSelected({ lift: true, ids: ['b1'] });
  assert.deepEqual(
    editor.state.markers.map((m) => [m.id, m.frame]),
    [
      ['m3', 41],
      ['m4', 105],
    ],
  );
});

test('UI ripple toggle synchronizes Studio and standalone toolbar button and controls edit behavior', () => {
  setupDom();
  const state = makeThreeClipState([
    { id: 'm1', frame: 50, label: 'Beat 50', color: '#6ea8fe' },
  ]);
  const { host, editor } = makeEditorHost(state);
  const studio = new Studio();
  studio.open({ ...host, editor, title: () => 'Test', state: () => 'ready' });
  const studioToggle = findAll(studio.root, (n) => n.dataset?.action === 'toggle-ripple-markers')[0];
  assert.equal(studioToggle, editor.rippleMarkersButton);

  assert.equal(editor.rippleMarkersButton.getAttribute('aria-pressed'), 'true');
  studioToggle.dispatchEvent({ type: 'click', target: studioToggle, bubbles: true, preventDefault() {}, stopPropagation() {} });
  assert.equal(editor.rippleMarkers, false);
  assert.equal(editor.rippleMarkersButton.getAttribute('aria-pressed'), 'false');

  // Delete Clip 1 (39f) with ripple OFF -> m1 stays at 50 (clamped within [0, 67])
  editor.selected = 0;
  editor.selectedIds = new Set(['b1']);
  editor.deleteSelected();
  assert.equal(editor.state.markers[0].frame, 50);

  // Toggle back ON via setRippleMarkers
  editor.setRippleMarkers(true);
  assert.equal(editor.rippleMarkersButton.getAttribute('aria-pressed'), 'true');
  studio.close();
});

test('legacy out-of-bounds markers clamp in Studio.jumpToMarker and compact/expanded ruler renderers', () => {
  setupDom();
  const legacyState = makeThreeClipState([
    { id: 'm1', frame: 20, label: 'Valid', color: '#f0b84a' },
    { id: 'm_oob', frame: 500, label: 'Stale past end', color: '#ff8a8a' },
  ]);
  const { editor } = makeEditorHost(legacyState);
  const total = model.totalFrames(editor.state); // 107
  const maxFrame = total - 1; // 106

  // Compact ruler pin should clamp data-frame and left position to maxFrame (106)
  editor.renderRuler();
  const pins = findAll(editor.rulerEl, (n) => n.classList?.contains('h3ct-marker'));
  const oobPin = pins.find((p) => p.dataset.markerId === 'm_oob');
  assert.ok(oobPin);
  assert.equal(oobPin.dataset.frame, String(maxFrame));

  // Studio.jumpToMarker clamps seek target to maxFrame (106) instead of 500
  const seekCalls = [];
  const fakeStudio = Object.create(Studio.prototype);
  fakeStudio.host = { editor };
  fakeStudio.currentPlayheadFrame = () => 30;
  fakeStudio.seekTimeline = (frame) => { seekCalls.push(frame); };

  const target = fakeStudio.jumpToMarker(1);
  assert.equal(target?.id, 'm_oob');
  assert.deepEqual(seekCalls, [maxFrame]);

  // Editor.jumpToMarker also clamps raw out-of-bounds frame
  let playheadSeek = null;
  editor.seekPlayheadTo = (f) => { playheadSeek = f; };
  editor.jumpToMarker(500);
  assert.equal(playheadSeek, maxFrame);
});

test('undo/redo restores both clips and rippled/removed markers atomically in a single undo step', () => {
  setupDom();
  const state = makeThreeClipState([
    { id: 'm1', frame: 10, label: 'Clip 1', color: '#f0b84a' },
    { id: 'm2', frame: 50, label: 'Clip 2', color: '#6ea8fe' },
    { id: 'm3', frame: 85, label: 'Clip 3', color: '#7cd4a7' },
  ]);
  const { host, editor } = makeEditorHost(state);

  // Delete Clip 2
  editor.selected = 1;
  editor.selectedIds = new Set(['b2']);
  editor.deleteSelected();
  assert.equal(editor.state.boxes.length, 2);
  assert.deepEqual(editor.state.markers.map((m) => [m.id, m.frame]), [['m1', 10], ['m3', 51]]);

  // Single undo restores Clip 2 AND all 3 markers at exact pre-edit frames
  assert.equal(host.undo(), true);
  assert.equal(editor.state.boxes.length, 3);
  assert.deepEqual(
    editor.state.markers.map((m) => [m.id, m.frame]),
    [['m1', 10], ['m2', 50], ['m3', 85]],
  );

  // Single redo reapplies both clip deletion and marker ripple
  assert.equal(host.redo(), true);
  assert.equal(editor.state.boxes.length, 2);
  assert.deepEqual(editor.state.markers.map((m) => [m.id, m.frame]), [['m1', 10], ['m3', 51]]);
});

test('multi-track cutaway deletion re-anchors markers to highest-priority surviving clip and drops only when no clip survives', () => {
  setupDom();
  const mtState = model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Cutaway test',
    tracks: [
      { id: 'v1', type: 'video', name: 'Video 1' },
      { id: 'v2', type: 'video', name: 'Video 2' },
      { id: 'v3', type: 'video', name: 'Video 3' },
    ],
    boxes: [
      { id: 'v1_base', track: 'v1', start: 0, frames: 100, exact: true, prompt: 'Base', cut: true, seed: 1, first: '', last: '' },
      { id: 'v2_cut', track: 'v2', start: 30, frames: 30, exact: true, prompt: 'Cutaway', cut: true, seed: 2, first: '', last: '' },
      { id: 'v3_top', track: 'v3', start: 35, frames: 20, exact: true, prompt: 'Top', cut: true, seed: 3, first: '', last: '' },
      { id: 'v2_gap', track: 'v2', start: 110, frames: 30, exact: true, prompt: 'Over gap', cut: true, seed: 4, first: '', last: '' },
    ],
    markers: [
      { id: 'm_under_v3', frame: 45, label: 'Under v3+v2+v1', color: '#f0b84a' },
      { id: 'm_over_gap', frame: 120, label: 'Over gap on v2', color: '#ff8a8a' },
    ],
  }));

  const { editor } = makeEditorHost(mtState);

  // 1. Delete v3_top while also moving v2_cut by +5: m_under_v3 re-anchors to highest-priority surviving clip (v2_cut, not v1_base) -> 45 + 5 = 50
  editor.trackEditor.mutate((s) => {
    s.boxes = s.boxes.filter((b) => b.id !== 'v3_top');
    const v2 = s.boxes.find((b) => b.id === 'v2_cut');
    v2.start += 5;
    return 'v2_cut';
  });
  assert.deepEqual(
    editor.state.markers.map((m) => [m.id, m.frame]),
    [
      ['m_under_v3', 50],
      ['m_over_gap', 120],
    ],
  );

  // 2. Delete v2_cut: v1_base ([0, 100)) still survives underneath frame 50 -> marker survives at 50!
  editor.trackEditor.deleteSelected({ lift: true, ids: ['v2_cut'] });
  assert.deepEqual(
    editor.state.markers.map((m) => [m.id, m.frame]),
    [
      ['m_under_v3', 50],
      ['m_over_gap', 120],
    ],
  );

  // 3. Delete v2_gap (no underlying clip on v1 at frame 120): m_over_gap is dropped!
  editor.trackEditor.deleteSelected({ lift: true, ids: ['v2_gap'] });
  assert.deepEqual(
    editor.state.markers.map((m) => [m.id, m.frame]),
    [
      ['m_under_v3', 50],
    ],
  );
});

test('ExpandedTimeline marker pins clamp against baseFrames (not output totalFrames) when an inserting bridge is active', () => {
  setupDom();
  const state = model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Bridge sequence',
    boxes: [
      { id: 'b1', frames: 39, prompt: 'Shot 1', cut: true, seed: 1, first: '', last: '' },
      { id: 'b2', frames: 39, prompt: 'Shot 2', cut: true, seed: 2, first: '', last: '' },
    ],
    bridges: [
      { before: 'b2', mode: 'insert', frames: 29, seed: 9, prompt: 'Bridge' },
    ],
    markers: [
      { id: 'm_oob', frame: 500, label: 'Legacy OOB', color: '#ff8a8a' },
    ],
  }));
  const { editor } = makeEditorHost(state);
  const baseTotal = model.totalFrames(editor.state); // 78
  const expectedMax = baseTotal - 1; // 77 (NOT 78 + 29 - 1 = 106)

  const expanded = new ExpandedTimeline(editor);
  expanded.active = true;
  expanded.render();
  assert.ok(expanded._spans.totalFrames > expanded._spans.baseFrames, 'inserting bridge should inflate output totalFrames');
  const pin = findAll(expanded.rulerMarkerLayer, (n) => n.dataset?.markerId === 'm_oob')[0];
  assert.ok(pin, 'expected expanded marker pin to render');
  assert.equal(pin.dataset.frame, String(expectedMax));
});

test('multi-track TrackEditor.slipDrag keeps markers stationary via mutate({ reconcileMarkers: false })', () => {
  setupDom();
  const mtState = model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Slip test',
    tracks: [{ id: 'v1', type: 'video', name: 'Video 1' }],
    boxes: [
      { id: 'b1', track: 'v1', start: 0, frames: 56, trim_in: 5, trim_out: 44, prompt: 'V1-A', cut: true, seed: 1, first: '', last: '' },
      { id: 'b2', track: 'v1', start: 39, frames: 34, prompt: 'V1-B', cut: false, seed: 2, first: '', last: '' },
    ],
    markers: [
      { id: 'm1', frame: 15, label: 'Mid b1', color: '#f0b84a' },
      { id: 'm2', frame: 50, label: 'Mid b2', color: '#6ea8fe' },
    ],
  }));
  const { editor } = makeEditorHost(mtState);
  const ok = editor.trackEditor.mutate(
    (s) => {
      model.slipClip(s, 0, 6);
      return 'b1';
    },
    { reconcileMarkers: false },
  );
  assert.equal(ok, true);
  assert.equal(editor.state.boxes[0].trim_in, 11);
  assert.equal(editor.state.boxes[0].trim_out, 50);
  assert.deepEqual(
    editor.state.markers.map((m) => [m.id, m.frame]),
    [
      ['m1', 15],
      ['m2', 50],
    ],
  );
});

test('commitClipEditsForRender, splitBox, Studio insert-after, and importVideoBatch relink reconcile markers', async () => {
  setupDom();

  // 1. commitClipEditsForRender bakes trim_in and reconciles downstream markers while preserving local offset
  const bakeState = makeThreeClipState([
    { id: 'm1', frame: 15, label: 'On b1', color: '#f0b84a' },
    { id: 'm2', frame: 50, label: 'On b2', color: '#6ea8fe' },
  ]);
  model.trimClip(bakeState, 0, { trim_in: 5, trim_out: 30 }); // b1 visible 25f [0,25), m1->10, m2->36 (25+11)
  assert.deepEqual(bakeState.markers.map((m) => [m.id, m.frame]), [['m1', 10], ['m2', 36]]);
  const baked = model.commitClipEditsForRender(bakeState, 0, 39);
  assert.equal(baked, true);
  // b1 has continuing follower b2, so commitClipEditsForRender snaps 25 -> 22 (17+5): m1 stays at 10, m2 shifts to 22 + 11 = 33
  assert.deepEqual(bakeState.markers.map((m) => [m.id, m.frame]), [['m1', 10], ['m2', 33]]);

  // 2. splitBox (h3c_shot_split.mjs) splits multi-shot clip and maps markers to left/right halves + downstream
  const splitState = model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Split test',
    boxes: [
      {
        id: 'b1',
        frames: 73,
        prompt: '[Shot 1] Wide alley.\n[Shot 2] At 00:01.500, Close-up on hand.',
        cut: true,
        seed: 1,
        first: '',
        last: '',
      },
      { id: 'b2', frames: 34, prompt: 'Next', cut: false, seed: 2, first: '', last: '' },
    ],
    markers: [
      { id: 'm_left', frame: 10, label: 'Shot 1', color: '#f0b84a' },
      { id: 'm_right', frame: 55, label: 'Shot 2', color: '#6ea8fe' },
      { id: 'm_down', frame: 85, label: 'Clip 2 (offset 12)', color: '#7cd4a7' },
    ],
  }));
  const timing = splitBox(splitState, 0, 2, 39);
  const b2Start = tracks.startFrame(splitState, 'b2', (_, i) => model.visibleFrames(splitState, i));
  assert.equal(splitState.markers.find((m) => m.id === 'm_left').frame, 10);
  assert.equal(splitState.markers.find((m) => m.id === 'm_right').frame, timing.left + (55 - Math.round(timing.cut)));
  assert.equal(splitState.markers.find((m) => m.id === 'm_down').frame, b2Start + 12);

  // 3. Studio._insertOutlineClipAfter (single-track) shifts downstream markers
  const insertState = makeThreeClipState([
    { id: 'm1', frame: 10, label: 'Clip 1', color: '#f0b84a' },
    { id: 'm2', frame: 50, label: 'Clip 2 (offset 11)', color: '#6ea8fe' },
  ]);
  const { host, editor } = makeEditorHost(insertState);
  const studio = new Studio();
  studio.open({ ...host, editor, title: () => 'Test', state: () => 'ready' });
  studio._insertOutlineClipAfter(0);
  const b2AfterInsert = tracks.startFrame(editor.state, 'b2', (_, i) => model.visibleFrames(editor.state, i));
  assert.deepEqual(
    editor.state.markers.map((m) => [m.id, m.frame]),
    [
      ['m1', 10],
      ['m2', b2AfterInsert + 11],
    ],
  );
  studio.close();

  // 4. importVideoBatch relink shifts downstream markers when relinked clip duration changes
  const relinkState = makeThreeClipState([
    { id: 'm1', frame: 10, label: 'Clip 1', color: '#f0b84a' },
    { id: 'm2', frame: 50, label: 'Clip 2 (offset 11)', color: '#6ea8fe' },
  ]);
  await importVideoBatch(
    [{ name: 'new.mp4', type: 'video/mp4' }],
    {
      state: relinkState,
      host: {
        importVideo: async () => ({ box_id: 'b1', frames: 60, entry: { source_name: 'new.mp4', created: 't1' } }),
        setActiveTake: () => {},
      },
      relinkIndex: 0,
    },
  );
  assert.deepEqual(
    relinkState.markers.map((m) => [m.id, m.frame]),
    [
      ['m1', 10],
      ['m2', 60 + 11],
    ],
  );
});

test('composite applyPasteAttributes and multi-select single-track move avoid intermediate premature clamping', () => {
  setupDom();

  // 1. applyPasteAttributes changing exact=false + frames=73 on Clip 1 & Clip 2 without prematurely clamping Clip 3 marker
  const pasteState = model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Paste test',
    boxes: [
      { id: 'b1', frames: 39, exact: true, prompt: 'Shot 1', cut: true, seed: 1, first: '', last: '' },
      { id: 'b2', frames: 34, exact: true, prompt: 'Shot 2', cut: false, seed: 2, first: '', last: '' },
      { id: 'b3', frames: 34, prompt: 'Shot 3', cut: false, seed: 3, first: '', last: '' },
    ],
    markers: [
      { id: 'm3', frame: 95, label: 'Clip 3 (offset 22)', color: '#7cd4a7' },
    ],
  }));
  applyPasteAttributes(pasteState, [0, 1], { exact: false, frames: 73 }, ['length'], 39);
  const b3Start = tracks.startFrame(pasteState, 'b3', (_, i) => model.visibleFrames(pasteState, i));
  assert.equal(pasteState.markers[0].frame, b3Start + 22);

  // 2. Multi-select single-track move() reconciles once after all selected clips finish moving
  const moveState = makeThreeClipState([
    { id: 'm1', frame: 10, label: 'Clip 1 (offset 10)', color: '#f0b84a' },
    { id: 'm2', frame: 50, label: 'Clip 2 (offset 11)', color: '#6ea8fe' },
    { id: 'm3', frame: 85, label: 'Clip 3 (offset 12)', color: '#7cd4a7' },
  ]);
  const { editor } = makeEditorHost(moveState);
  editor.selected = 0;
  editor.selectedIds = new Set(['b1', 'b2']);
  editor.move(+1);
  // Order becomes: b3, b1, b2
  const sB3 = tracks.startFrame(editor.state, 'b3', (_, i) => model.visibleFrames(editor.state, i));
  const sB1 = tracks.startFrame(editor.state, 'b1', (_, i) => model.visibleFrames(editor.state, i));
  const sB2 = tracks.startFrame(editor.state, 'b2', (_, i) => model.visibleFrames(editor.state, i));
  assert.deepEqual(
    editor.state.markers.map((m) => [m.id, m.frame]),
    [
      ['m3', sB3 + 12],
      ['m1', sB1 + 10],
      ['m2', sB2 + 11],
    ],
  );
});

test('buildMarkerIndexEntries clamps legacy OOB markers and StillPromptPreparation.usePrepared preserves ripple pref', () => {
  setupDom();
  const state = makeThreeClipState([
    { id: 'm_oob', frame: 999, label: 'Legacy OOB', color: '#ff8a8a' },
  ]);
  const entries = buildMarkerIndexEntries(state);
  assert.equal(entries[0].frame, model.totalFrames(state) - 1);

  // StillPromptPreparation.usePrepared swaps editor.state: rippleMarkers=false must remain applied to new state
  const { editor } = makeEditorHost(state);
  editor.setRippleMarkers(false);
  assert.equal(model.getMarkerRipple(editor.state), false);
  editor.state.boxes[0].previews = [{ target: { kind: 'first' }, still_prompt: 'Old manual prompt' }];
  editor.state.still_prompt_preparation = {
    version: 1,
    instructions: '',
    source: {},
    prompts: [{ prompt: 'Prepared still prompt', members: [{ box: 'b1', target: { kind: 'first' } }] }],
  };
  editor.commit(false);
  const prevState = editor.state;
  const prep = new StillPromptPreparation(editor, () => {});
  prep.usePrepared();
  assert.notEqual(editor.state, prevState, 'usePrepared should swap editor.state');
  assert.equal(editor.rippleMarkers, false);
  assert.equal(model.getMarkerRipple(editor.state), false);
});

test('splitBox rounds fractional shot timestamps and does not shift continuing-clip markers by -1', () => {
  setupDom();

  // 1. Fractional shot timestamp: At 00:01.200 -> 1.2 * 24 = 28.8 -> boundary rounds to 29
  const fracState = model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Fractional split test',
    boxes: [
      {
        id: 'b1',
        frames: 73,
        prompt: '[Shot 1] Wide alley.\n[Shot 2] At 00:01.200, Close-up on hand.',
        cut: true,
        seed: 1,
        first: '',
        last: '',
      },
      { id: 'b2', frames: 34, prompt: 'Next', cut: false, seed: 2, first: '', last: '' },
    ],
    markers: [
      { id: 'm_left', frame: 10, label: 'Shot 1', color: '#f0b84a' },
      { id: 'm_right', frame: 55, label: 'Shot 2', color: '#6ea8fe' },
      { id: 'm_down', frame: 85, label: 'Clip 2 (offset 12)', color: '#7cd4a7' },
    ],
  }));
  const fracTiming = splitBox(fracState, 0, 2, 39);
  assert.ok(!Number.isInteger(fracTiming.cut), `expected fractional timing.cut, got ${fracTiming.cut}`);
  const expectedFracBoundary = Math.round(fracTiming.cut);
  assert.equal(expectedFracBoundary, 29);
  for (const m of fracState.markers) {
    assert.ok(Number.isInteger(m.frame), `marker ${m.id} frame must be an integer, got ${m.frame}`);
  }
  const fracB2Start = tracks.startFrame(fracState, 'b2', (_, i) => model.visibleFrames(fracState, i));
  assert.equal(fracState.markers.find((m) => m.id === 'm_left').frame, 10);
  assert.equal(fracState.markers.find((m) => m.id === 'm_right').frame, fracTiming.left + (55 - expectedFracBoundary));
  assert.equal(fracState.markers.find((m) => m.id === 'm_down').frame, fracB2Start + 12);

  // 2. Continuing-clip split (carry > 0): boundary uses Math.round(timing.cut) without +1 preview offset
  const contState = model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Continuing split test',
    boxes: [
      { id: 'b0', frames: 39, prompt: 'Lead-in', cut: true, seed: 1, first: '', last: '' },
      {
        id: 'b1',
        frames: 68,
        prompt: '[Shot 1] Wide alley.\n[Shot 2] At 00:03.000, Close-up on hand.',
        cut: false,
        seed: 2,
        first: '',
        last: '',
      },
      { id: 'b2', frames: 34, prompt: 'Next', cut: false, seed: 3, first: '', last: '' },
    ],
    markers: [
      { id: 'm_lead', frame: 10, label: 'Lead-in', color: '#f0b84a' },
      { id: 'm_left', frame: 39 + 10, label: 'Shot 1 in continuing b1', color: '#f0b84a' },
      { id: 'm_right', frame: 39 + 55, label: 'Shot 2 in continuing b1', color: '#6ea8fe' },
      { id: 'm_down', frame: 39 + 68 + 12, label: 'Clip 2 (offset 12)', color: '#7cd4a7' },
    ],
  }));
  const contTiming = splitBox(contState, 1, 2, 39);
  assert.ok(contTiming.carry > 0, `expected continuing clip carry > 0, got ${contTiming.carry}`);
  const contBoundary = Math.round(contTiming.cut);
  const contRightStart = 39 + contTiming.left;
  const contB2Start = tracks.startFrame(contState, 'b2', (_, i) => model.visibleFrames(contState, i));
  for (const m of contState.markers) {
    assert.ok(Number.isInteger(m.frame), `marker ${m.id} frame must be an integer, got ${m.frame}`);
  }
  assert.equal(contState.markers.find((m) => m.id === 'm_lead').frame, 10);
  assert.equal(contState.markers.find((m) => m.id === 'm_left').frame, 39 + 10);
  assert.equal(
    contState.markers.find((m) => m.id === 'm_right').frame,
    contRightStart + (55 - contBoundary),
    'continuing-clip right-half marker must not shift -1 frame early',
  );
  assert.equal(contState.markers.find((m) => m.id === 'm_down').frame, contB2Start + 12);
});

test('applyBulkFrames, applyBulkExact, and applyBulkJoin reconcile markers while respecting #491 non-destructive protection', () => {
  setupDom();

  // 1. Trimmed clips are protected by #491: applyBulkFrames / applyBulkExact skip them and leave markers intact.
  const protectedState = model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Bulk protected trim test',
    boxes: [
      { id: 'b1', frames: 39, trim_in: 10, prompt: 'Shot 1', cut: true, seed: 1, first: '', last: '' },
      { id: 'b2', frames: 34, prompt: 'Shot 2', cut: true, seed: 2, first: '', last: '' },
    ],
    markers: [
      { id: 'm1', frame: 8, label: 'On trimmed b1 (local 8)', color: '#f0b84a' },
      { id: 'm2', frame: 29 + 10, label: 'On b2 (local 10)', color: '#6ea8fe' },
    ],
  }));
  const framesProtectedRes = applyBulkFrames(protectedState, [0], 68, 39);
  assert.equal(framesProtectedRes.changed, false);
  assert.equal(framesProtectedRes.skippedProtected, 1);
  assert.equal(protectedState.boxes[0].trim_in, 10);
  assert.deepEqual(
    protectedState.markers.map((m) => [m.id, m.frame]),
    [
      ['m1', 8],
      ['m2', 29 + 10],
    ],
  );
  const exactProtectedRes = applyBulkExact(protectedState, [0], true, 39);
  assert.equal(exactProtectedRes.changed, false);
  assert.equal(exactProtectedRes.skippedProtected, 1);
  assert.equal(protectedState.boxes[0].trim_in, 10);

  // 2. Editable freeze clip updated via applyBulkFrames reconciles downstream markers.
  const freezeState = model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Bulk freeze hold test',
    boxes: [
      { id: 'b1', frames: 39, prompt: 'Shot 1', cut: true, seed: 1, first: '', last: '' },
      {
        id: 'fz',
        frames: 24,
        prompt: 'Freeze',
        cut: true,
        seed: 2,
        first: '',
        last: '',
        freeze: { source_take: 'take_b1', source_frame: 20, frames: 24 },
      },
      { id: 'b2', frames: 34, prompt: 'Shot 2', cut: true, seed: 3, first: '', last: '' },
    ],
    markers: [
      { id: 'm_fz', frame: 39 + 5, label: 'On freeze (local 5)', color: '#f0b84a' },
      { id: 'm_b2', frame: 39 + 24 + 10, label: 'On b2 (local 10)', color: '#6ea8fe' },
    ],
  }));
  const freezeRes = applyBulkFrames(freezeState, [1], 40, 39);
  assert.equal(freezeRes.changed, true);
  assert.equal(freezeRes.updatedFreeze, 1);
  assert.equal(freezeState.boxes[1].freeze.frames, 40);
  assert.deepEqual(
    freezeState.markers.map((m) => [m.id, m.frame]),
    [
      ['m_fz', 39 + 5],
      ['m_b2', 39 + 40 + 10],
    ],
  );

  // 3. Unprotected clips updated via applyBulkExact + applyBulkJoin reconcile markers cleanly.
  const bulkExactState = model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Bulk exact + join test',
    boxes: [
      { id: 'b1', frames: 48, exact: true, prompt: 'Shot 1', cut: true, seed: 1, first: '', last: '' },
      { id: 'b2', frames: 34, prompt: 'Shot 2', cut: true, seed: 2, first: '', last: '' },
    ],
    markers: [
      { id: 'm1', frame: 8, label: 'On b1 (local 8)', color: '#f0b84a' },
      { id: 'm2', frame: 48 + 10, label: 'On b2 (local 10)', color: '#6ea8fe' },
    ],
  }));
  const exactRes = applyBulkExact(bulkExactState, [0], false, 39);
  assert.equal(exactRes.changed, true);
  const b2StartAfterExact = tracks.startFrame(bulkExactState, 'b2', (_, i) => model.visibleFrames(bulkExactState, i));
  assert.deepEqual(
    bulkExactState.markers.map((m) => [m.id, m.frame]),
    [
      ['m1', 8],
      ['m2', b2StartAfterExact + 10],
    ],
  );

  // Multi-track applyBulkJoin switching to continue snaps clip length and ripple-pulls following selected clips + markers.
  const mtJoinState = model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Multi-track bulk join test',
    tracks: [{ id: 'v1', name: 'V1', kind: 'video', order: 0 }],
    boxes: [
      { id: 'b1', track: 'v1', start: 0, frames: 39, prompt: 'Shot 1', cut: true, seed: 1, first: '', last: '' },
      { id: 'b2', track: 'v1', start: 39, frames: 68, prompt: 'Shot 2', cut: true, seed: 2, first: '', last: '' },
      { id: 'b3', track: 'v1', start: 39 + 68, frames: 39, prompt: 'Shot 3', cut: true, seed: 3, first: '', last: '' },
    ],
    markers: [
      { id: 'm2', frame: 39 + 10, label: 'On b2', color: '#f0b84a' },
      { id: 'm3', frame: 39 + 68 + 12, label: 'On b3', color: '#6ea8fe' },
    ],
  }));
  const joinRes = applyBulkJoin(mtJoinState, [1, 2], 'continue', 39);
  assert.equal(joinRes.changed, true);
  assert.equal(mtJoinState.markers.find((m) => m.id === 'm2').frame, mtJoinState.boxes[1].start + 10);
  assert.equal(mtJoinState.markers.find((m) => m.id === 'm3').frame, mtJoinState.boxes[2].start + 12);
});

test('reconcileMarkers binary-search ownerAt handles exact boundaries, gaps, zero-length spans, and out-of-range frames', () => {
  // Multi-track state with gaps [39, 50) and [100, 120), plus v2 overlay [60, 80)
  const mtState = model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Boundary & gap test',
    tracks: [
      { id: 'v1', type: 'video', name: 'V1' },
      { id: 'v2', type: 'video', name: 'V2' },
    ],
    boxes: [
      { id: 'b1', track: 'v1', start: 0, frames: 39, exact: true, cut: true, prompt: 'A', seed: 1, first: '', last: '' },
      { id: 'b2', track: 'v1', start: 50, frames: 50, exact: true, cut: true, prompt: 'B', seed: 2, first: '', last: '' },
      { id: 'b3', track: 'v2', start: 60, frames: 20, exact: true, cut: true, prompt: 'C', seed: 3, first: '', last: '' },
      { id: 'b4', track: 'v1', start: 120, frames: 30, exact: true, cut: true, prompt: 'D', seed: 4, first: '', last: '' },
    ],
    markers: [
      { id: 'm_start', frame: 0, label: 'Start of b1', color: '#f0b84a' },
      { id: 'm_end1', frame: 38, label: 'Last frame of b1', color: '#f0b84a' },
      { id: 'm_gap1_start', frame: 39, label: 'Start of gap 1', color: '#6ea8fe' },
      { id: 'm_gap1_mid', frame: 44, label: 'Mid gap 1', color: '#6ea8fe' },
      { id: 'm_b2_start', frame: 50, label: 'Start of b2', color: '#7cd4a7' },
      { id: 'm_b3_start', frame: 60, label: 'Start of v2 overlay', color: '#ff8a8a' },
      { id: 'm_b3_end', frame: 79, label: 'End of v2 overlay', color: '#ff8a8a' },
      { id: 'm_b2_after_v2', frame: 80, label: 'First frame of b2 after v2', color: '#7cd4a7' },
      { id: 'm_gap2', frame: 110, label: 'Gap 2', color: '#6ea8fe' },
      { id: 'm_b4_end', frame: 149, label: 'Last frame of b4', color: '#f0b84a' },
      { id: 'm_oob', frame: 300, label: 'Past end', color: '#ff8a8a' },
    ],
  }));

  const before = model.snapshotClipPlacements(mtState);
  // Shift b2 by +5, b3 by +10, b4 by -10
  mtState.boxes[1].start = 55;
  mtState.boxes[2].start = 70;
  mtState.boxes[3].start = 110;
  model.reconcileMarkers(mtState, before);

  assert.deepEqual(
    mtState.markers.map((m) => [m.id, m.frame]),
    [
      ['m_start', 0],
      ['m_end1', 38],
      ['m_gap1_start', 39],  // unowned gap frame preserved
      ['m_gap1_mid', 44],    // unowned gap frame preserved
      ['m_b2_start', 55],    // moved with b2 (+5)
      ['m_b3_start', 70],    // moved with b3 (+10)
      ['m_b2_after_v2', 85], // moved with b2 (+5)
      ['m_b3_end', 89],      // moved with b3 (+10)
      ['m_gap2', 110],       // unowned gap frame preserved
      ['m_b4_end', 139],     // moved with b4 (-10) and clamped to maxFrame 139
      ['m_oob', 139],        // unowned OOB frame clamped to maxFrame 139
    ],
  );

  // Synthetic linear snapshot with a zero-length placement between two non-empty placements
  const linState = makeThreeClipState([
    { id: 'm_at_39', frame: 39, label: 'Exact boundary after zero-length span', color: '#f0b84a' },
  ]);
  const baseSnap = model.snapshotClipPlacements(linState);
  const snapWithZero = {
    ...baseSnap,
    placements: [
      baseSnap.placements[0],
      { ...baseSnap.placements[1], id: 'zero', start: 39, end: 39, visible: 0 },
      baseSnap.placements[1],
      baseSnap.placements[2],
    ],
  };
  // Trim b1 by 10 -> b2 moves from 39 to 29, so m_at_39 (owned by b2, not zero) moves to 29
  model.withSuppressedMarkerReconcile(linState, () => model.trimClip(linState, 0, { trim_in: 10 }));
  model.reconcileMarkers(linState, snapWithZero);
  assert.equal(linState.markers[0].frame, 29);
});

test('ripple-off edits clamp out-of-bounds markers and honor explicit rippleMarkers overrides across model and UI callers', async () => {
  setupDom();

  // 1. Model trimClip with state ripple=false and explicit rippleMarkers=true override
  const overrideState = makeThreeClipState([
    { id: 'm2', frame: 50, label: 'Clip 2', color: '#6ea8fe' },
  ]);
  model.setMarkerRipple(overrideState, false);
  model.trimClip(overrideState, 0, { trim_in: 10, rippleMarkers: true });
  assert.equal(overrideState.markers[0].frame, 40, 'explicit rippleMarkers:true should ripple even when state ripple is false');

  // State ripple=true with explicit rippleMarkers:false should NOT ripple, only clamp
  model.setMarkerRipple(overrideState, true);
  overrideState.markers.push({ id: 'm_end', frame: 96, label: 'Near end', color: '#7cd4a7' });
  model.trimClip(overrideState, 0, { trim_out: 29, rippleMarkers: false }); // total drops by 10 (97 -> 87, max 86)
  assert.deepEqual(
    overrideState.markers.map((m) => [m.id, m.frame]),
    [
      ['m2', 40],
      ['m_end', 86],
    ],
  );

  // 2. TrackEditor.mutate with rippleMarkers=false clamps OOB markers while keeping in-bounds markers stationary
  const mtState = model.parseState(JSON.stringify({
    version: 1,
    prompt: 'MT ripple off',
    tracks: [{ id: 'v1', type: 'video', name: 'V1' }],
    boxes: [
      { id: 'b1', track: 'v1', start: 0, frames: 39, cut: true, prompt: 'A', seed: 1, first: '', last: '' },
      { id: 'b2', track: 'v1', start: 39, frames: 34, cut: false, prompt: 'B', seed: 2, first: '', last: '' },
    ],
    markers: [
      { id: 'm1', frame: 10, label: 'Early', color: '#f0b84a' },
      { id: 'm2', frame: 70, label: 'Late', color: '#6ea8fe' },
    ],
  }));
  const { editor } = makeEditorHost(mtState);
  editor.setRippleMarkers(false);
  editor.trackEditor.deleteSelected({ lift: false, ids: ['b2'] }); // total drops 73 -> 39 (max 38)
  assert.deepEqual(
    editor.state.markers.map((m) => [m.id, m.frame]),
    [
      ['m1', 10],
      ['m2', 38],
    ],
  );

  // 3. applyBulkFrames with ripple=false clamps OOB markers without shifting in-bounds markers
  const bulkState = makeThreeClipState([
    { id: 'm1', frame: 25, label: 'In bounds', color: '#f0b84a' },
    { id: 'm2', frame: 105, label: 'OOB after shrink', color: '#6ea8fe' },
  ]);
  model.setMarkerRipple(bulkState, false);
  applyBulkFrames(bulkState, [0, 1, 2], 22, 39);
  const bulkMax = model.totalFrames(bulkState) - 1;
  assert.deepEqual(
    bulkState.markers.map((m) => [m.id, m.frame]),
    [
      ['m1', 25],
      ['m2', bulkMax],
    ],
  );

  // 4. importVideoBatch relink with ripple=false clamps OOB markers when relinked clip shrinks
  const relinkState = makeThreeClipState([
    { id: 'm1', frame: 20, label: 'Fixed', color: '#f0b84a' },
    { id: 'm2', frame: 105, label: 'OOB after relink shrink', color: '#6ea8fe' },
  ]);
  model.setMarkerRipple(relinkState, false);
  await importVideoBatch(
    [{ name: 'short.mp4', type: 'video/mp4' }],
    {
      state: relinkState,
      host: {
        importVideo: async () => ({ box_id: 'b1', frames: 10, entry: { source_name: 'short.mp4', created: 't1' } }),
        setActiveTake: () => {},
      },
      relinkIndex: 0,
    },
  );
  assert.deepEqual(
    relinkState.markers.map((m) => [m.id, m.frame]),
    [
      ['m1', 20],
      ['m2', model.totalFrames(relinkState) - 1],
    ],
  );
});


