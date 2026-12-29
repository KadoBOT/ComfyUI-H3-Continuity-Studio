import assert from 'node:assert/strict';
import test from 'node:test';
import { installDom, findAll } from './fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import * as tracks from '../../web/h3c_tracks.mjs';
import { TimelineEditor } from '../../web/h3c_timeline_editor.mjs';
import { Studio } from '../../web/h3c_studio.mjs';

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

test('UI ripple toggle synchronizes compact and expanded buttons and controls edit behavior', () => {
  setupDom();
  const state = makeThreeClipState([
    { id: 'm1', frame: 50, label: 'Beat 50', color: '#6ea8fe' },
  ]);
  const { editor } = makeEditorHost(state);

  assert.equal(editor.rippleMarkersButton.getAttribute('aria-pressed'), 'true');
  editor.rippleMarkersButton.click();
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
