import test from 'node:test';
import assert from 'node:assert/strict';
import { findAll, installDom } from './fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import * as tracks from '../../web/h3c_tracks.mjs';
import {
  SNAP_BYPASS_KEY,
  isSnapBypass,
  collectSnapPoints,
  resolveSnap,
  resolveSnapFrame,
  createPercentTrackAdapter,
  createPixelTrackAdapter,
} from '../../web/h3c_timeline_interactions.mjs';
import { snapPlacement } from '../../web/h3c_track_editor.mjs';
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
  proto.getBoundingClientRect ??= () => ({ left: 0, top: 0, right: 1000, bottom: 100, width: 1000, height: 100 });
  proto.getClientRects ??= () => [proto.getBoundingClientRect()];
  proto.setCustomValidity ??= () => {};
  proto.checkValidity ??= () => true;
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
  proto.focus ??= function focus() { document.activeElement = this; };
  proto.blur ??= function blur() { if (document.activeElement === this) document.activeElement = null; };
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
      for (const cls of classes) if (!this.classList?.contains(cls)) return false;
      for (const [name, expected] of attrs) {
        const actual = this.getAttribute?.(name);
        if (actual == null) return false;
        if (expected !== null && actual !== expected) return false;
      }
      return Boolean(wantTag || classes.length || attrs.length);
    });
  };
  proto.closest ??= function closest(selector) {
    for (let cur = this; cur; cur = cur.parentNode) if (cur.matches?.(selector)) return cur;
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

  const winListeners = new Map();
  globalThis.window = globalThis;
  globalThis.addEventListener = (type, fn) => {
    const list = winListeners.get(type) ?? [];
    list.push(fn);
    winListeners.set(type, list);
  };
  globalThis.removeEventListener = (type, fn) => {
    const list = winListeners.get(type);
    if (!list) return;
    const i = list.indexOf(fn);
    if (i >= 0) list.splice(i, 1);
  };
  const dispatchWin = (evt) => {
    const list = [...(winListeners.get(evt.type) ?? [])];
    for (const fn of list) fn(evt);
  };
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  globalThis.innerWidth = 1440;
  globalThis.innerHeight = 900;
  globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  const store = new Map();
  globalThis.localStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)) };
  globalThis.CustomEvent ??= class CustomEvent {
    constructor(type, init = {}) { this.type = type; this.bubbles = Boolean(init.bubbles); this.detail = init.detail; }
    preventDefault() {}
    stopPropagation() {}
  };
  globalThis.getComputedStyle = () => ({ getPropertyValue: () => '', paddingLeft: '0px', paddingRight: '0px' });
  return { dispatchWin };
}

function pointerEvent(type, opts = {}) {
  return {
    type,
    button: 0,
    pointerId: 1,
    clientX: 0,
    clientY: 0,
    shiftKey: false,
    altKey: false,
    ctrlKey: false,
    metaKey: false,
    bubbles: false,
    preventDefault() {},
    stopPropagation() {},
    ...opts,
  };
}

function makeEditor(initialState, { status = null } = {}) {
  let undoCount = 0;
  const host = {
    text: JSON.stringify(initialState),
    read() { return this.text; },
    write(v) { this.text = v; },
    context: () => 39,
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    viewUrl: (f) => `/view/${f?.filename ?? f}`,
    changed() {},
    undoStep() { undoCount += 1; },
    async queue() {},
    projectAttached: false,
  };
  const editor = new TimelineEditor(host);
  if (status) {
    editor.status = status;
    for (const [id, st] of Object.entries(status.boxes ?? {})) editor.statusById.set(id, st);
  }
  const vp = editor.expandedTimeline.viewportEl;
  vp.clientWidth = 1200;
  vp.scrollWidth = 1200;
  vp.scrollLeft = 0;
  return { editor, host, getUndoCount: () => undoCount };
}

test('shared snap resolver gathers clip edges, markers, playhead, and beats when audioLanes.snapping is active', () => {
  const state = {
    version: 1,
    prompt: '',
    tracks: [{ id: 'v1', type: 'video', name: 'Video 1' }, { id: 'v2', type: 'video', name: 'Video 2' }],
    boxes: [
      { id: 'c1', track: 'v1', start: 0, frames: 90, prompt: '', seed: 1, cut: true },
      { id: 'c2', track: 'v2', start: 100, frames: 85, prompt: '', seed: 2, cut: true },
    ],
    markers: [{ id: 'm1', frame: 60, label: 'Hit' }],
  };
  const audioLanesOff = { snapping: false, beatFrames: () => [48, 72] };
  const audioLanesOn = { snapping: true, beatFrames: () => [48, 72] };

  const ptsOff = collectSnapPoints(state, { id: 'c2', playhead: 30, audioLanes: audioLanesOff });
  assert.equal(ptsOff.some((p) => p.kind === 'beat'), false);
  assert.equal(ptsOff.some((p) => p.kind === 'marker' && p.frame === 60), true);
  assert.equal(ptsOff.some((p) => p.kind === 'playhead' && p.frame === 30), true);
  assert.equal(ptsOff.some((p) => p.kind === 'clip' && p.frame === 90), true);

  const ptsOn = collectSnapPoints(state, { id: 'c2', playhead: 30, audioLanes: audioLanesOn });
  assert.equal(ptsOn.some((p) => p.kind === 'beat' && p.frame === 48), true);
  assert.equal(ptsOn.some((p) => p.kind === 'beat' && p.frame === 72), true);

  // Move snaps to beat 72 when snapping is active, ignores beat when inactive
  const snappedBeat = resolveSnap(state, { id: 'c2', track: 'v2', start: 70, end: 155, tolerance: 4, audioLanes: audioLanesOn, edge: 'move' });
  assert.equal(snappedBeat.start, 72);
  assert.equal(snappedBeat.guide, 72);
  assert.equal(snappedBeat.guideKind, 'beat');

  const noBeat = resolveSnap(state, { id: 'c2', track: 'v2', start: 70, end: 155, tolerance: 4, audioLanes: audioLanesOff, edge: 'move' });
  assert.equal(noBeat.start, 70);
  assert.equal(noBeat.guide, null);
});

test('resolveSnap integrates H3 17-frame grid and fitExact so guide always matches the final committed end frame', () => {
  const state = {
    version: 1,
    prompt: '',
    tracks: [{ id: 'v1', type: 'video', name: 'Video 1' }],
    boxes: [{ id: 'c1', track: 'v1', start: 0, frames: 90, prompt: '', seed: 1, cut: true }],
    markers: [],
  };
  // Beat at frame 60; fresh 17k+5 grid snaps 60 -> 56 (17*3+5). Guide MUST be 56, not 60!
  const audioLanes = { snapping: true, beatFrames: () => [60] };
  const gridRes = resolveSnap(state, {
    id: 'c1',
    track: 'v1',
    start: 0,
    end: 58,
    tolerance: 5,
    audioLanes,
    edge: 'end',
    grid: { exact: false, fresh: true, context: 39, maxFrames: 175 },
  });
  assert.equal(gridRes.end, model.snapFrames(60, true, 39, 175));
  assert.equal(gridRes.guide, gridRes.end, 'snap guide must match exact committed frame after model.snapFrames');

  // Exact mode fits exact duration and aligns guide to exact end
  const exactRes = resolveSnap(state, {
    id: 'c1',
    track: 'v1',
    start: 0,
    end: 58,
    tolerance: 5,
    audioLanes,
    edge: 'end',
    grid: { exact: true, fresh: true, context: 39, maxFrames: 175 },
  });
  assert.equal(exactRes.end, model.fitExact(60, true, 39, 175));
  assert.equal(exactRes.guide, exactRes.end);
});

test('Alt bypasses snapping while Shift remains dedicated to seam-slide and slip gestures', () => {
  assert.equal(SNAP_BYPASS_KEY, 'Alt');
  assert.equal(isSnapBypass({ altKey: true, shiftKey: false }), true);
  assert.equal(isSnapBypass({ altKey: false, shiftKey: true }), false);
  assert.equal(isSnapBypass({ altKey: false, shiftKey: false }), false);
});

test('percent and pixel view adapters convert coordinates and place guides cleanly', () => {
  const pct = createPercentTrackAdapter({ span: 200, widthPx: 1000 });
  assert.equal(pct.frameToPos(50), '25%');
  assert.equal(pct.durationToSize(100), '50%');
  assert.equal(pct.deltaPxToFrames(100), 20);

  const px = createPixelTrackAdapter({ frameToX: (f) => 10 + f * 2, pxPerFrame: 2, trackPadX: 10, guideOffsetX: 68 });
  assert.equal(px.frameToPos(25), '60px');
  assert.equal(px.deltaPxToFrames(24), 12);
  const guide = { hidden: true, style: {} };
  px.placeGuide(guide, 25);
  assert.equal(guide.hidden, false);
  assert.equal(guide.style.left, '128px');
  px.placeGuide(guide, null);
  assert.equal(guide.hidden, true);
});

test('TrackEditor: beat snapping, aligned 17f snap guide, live slip preview, collapsed expand cue, and Escape cancel', () => {
  const { dispatchWin } = setupDom();
  const state = {
    version: 1,
    prompt: '',
    tracks: [
      { id: 'v1', type: 'video', name: 'Video 1' },
      { id: 'v2', type: 'video', name: 'Video 2' },
    ],
    boxes: [
      { id: 'c1', track: 'v1', start: 0, frames: 90, trim_in: 10, trim_out: 80, prompt: '', seed: 1, cut: true },
      { id: 'c2', track: 'v2', start: 0, frames: 90, prompt: '', seed: 2, cut: true },
    ],
  };
  const { editor } = makeEditor(state, {
    status: { boxes: { c1: { status: 'done', frames: 90, video: { file: 'c1.mp4' } }, c2: { status: 'pending' } } },
  });
  editor.audioLanes.snapInput.checked = true;
  editor.audioLanes.beatFrames = () => [60];
  editor.trackEditor.render(200);

  // 1. Collapsed combined row exposes explicit expand cue button
  assert.equal(editor.trackEditor.expanded, false);
  const cue = findAll(editor.trackEditor.rows, (n) => n.dataset?.action === 'expand-lanes-cue')[0];
  assert.ok(cue, 'collapsed combined row must show an explicit expand cue');
  cue.click();
  assert.equal(editor.trackEditor.expanded, true);

  // 2. Resize drag snaps to beat 60 -> 17f grid 56, and .h3ct-snap-guide sits at exact 56/200 = 28%
  const v2Row = findAll(editor.trackEditor.rows, (n) => n.dataset?.track === 'v2')[0];
  const v2Body = v2Row.children[1];
  const c2El = findAll(v2Body, (n) => n.dataset?.boxId === 'c2')[0];
  const handle = findAll(c2El, (n) => n.classList?.contains('h3ct-handle'))[0];
  assert.ok(handle);
  // Drag right edge from 90 to ~58 (dx = -32 frames = -160px on width 1000, span 200) -> snaps to beat 60 -> grid 56
  handle.dispatchEvent(pointerEvent('pointerdown', { clientX: 450, currentTarget: handle }));
  c2El.dispatchEvent(pointerEvent('pointermove', { clientX: 290 }));
  const guide = findAll(v2Body, (n) => n.classList?.contains('h3ct-snap-guide'))[0];
  assert.ok(guide && !guide.hidden);
  const expectedGrid = model.snapFrames(60, true, 39, model.maxFrames(editor.state));
  assert.equal(guide.style.left, `${(100 * expectedGrid) / 200}%`);
  // Escape cancels drag and restores original width without mutating state
  dispatchWin({ type: 'keydown', key: 'Escape', preventDefault() {}, stopPropagation() {} });
  assert.equal(editor.state.boxes[1].frames, 90, 'Escape must not mutate timeline state');
  assert.equal(c2El.style.width, '45%');

  // 3. Live slip preview on trimmed rendered clip c1 during Shift+Drag
  const v1Row = findAll(editor.trackEditor.rows, (n) => n.dataset?.track === 'v1')[0];
  const v1Body = v1Row.children[1];
  const c1El = findAll(v1Body, (n) => n.dataset?.boxId === 'c1')[0];
  c1El.dispatchEvent(pointerEvent('pointerdown', { clientX: 100, shiftKey: true }));
  c1El.dispatchEvent(pointerEvent('pointermove', { clientX: 125, shiftKey: true }));
  const slipBadge = findAll(c1El, (n) => n.classList?.contains('h3ct-slip-preview'))[0];
  assert.ok(slipBadge, 'slipDrag must display live frame-offset preview');
  assert.match(slipBadge.textContent, /Slip \+5f/);
  // Commit on pointerup
  c1El.dispatchEvent(pointerEvent('pointerup', { clientX: 125, shiftKey: true }));
  assert.equal(editor.state.boxes[0].trim_in, 15);
  assert.equal(editor.state.boxes[0].trim_out, 85);
});

test('ExpandedTimeline: live edge drag geometry + snap + readout, clip reorder, audio drag + nudge, and interactive ruler range', () => {
  const { dispatchWin } = setupDom();
  const state = {
    version: 1,
    prompt: '',
    boxes: [
      { id: 'c1', frames: 90, prompt: 'First', seed: 1, cut: true },
      { id: 'c2', frames: 85, prompt: 'Second', seed: 2, cut: true },
    ],
    markers: [{ id: 'm1', frame: 60, label: 'BeatMark' }],
    audio_clips: [
      { slot: 'audio1', title: 'Track', start: 0, duration: 2, source_start: 0.5, source_duration: 6, peaks: [0.5, 0.8] },
    ],
  };
  const { editor, getUndoCount } = makeEditor(state);
  const et = editor.expandedTimeline;
  et.active = true;
  et.render();

  // 1. Edge resize drag updates col.style.width live, displays snap guide + readout pill, cancels cleanly on Escape
  const c1Node = et._videoNodes.get('c1');
  const origWidth = c1Node.col.style.width;
  const resizeHandle = findAll(c1Node.card, (n) => n.dataset?.resizeEdge === 'right')[0];
  assert.ok(resizeHandle);
  const undoBefore = getUndoCount();
  resizeHandle.dispatchEvent(pointerEvent('pointerdown', { clientX: 500, currentTarget: resizeHandle }));
  dispatchWin(pointerEvent('pointermove', { clientX: 350 }));
  assert.notEqual(c1Node.col.style.width, origWidth, 'card width must update live during pointermove');
  const guide = findAll(et.canvasEl, (n) => n.classList?.contains('h3cet-snap-guide'))[0];
  const readout = findAll(et.canvasEl, (n) => n.classList?.contains('h3cet-drag-readout'))[0];
  assert.ok(guide && !guide.hidden, 'snap guide must appear during edge drag');
  assert.ok(readout && !readout.hidden && /\df/.test(readout.textContent), 'readout pill must show frames');
  dispatchWin({ type: 'keydown', key: 'Escape', preventDefault() {}, stopPropagation() {} });
  assert.equal(c1Node.col.style.width, origWidth, 'Escape must restore pre-drag width');
  assert.equal(editor.state.boxes[0].frames, 90, 'Escape must not mutate frames');
  assert.equal(getUndoCount(), undoBefore, 'cancelled drag must not add undo steps');

  // 2. Single-track video card drag-to-reorder previews drop slot and commits reorder on pointerup
  const c1Card = et._videoNodes.get('c1').card;
  const g1 = et._layout.geom.c1;
  const g2 = et._layout.geom.c2;
  c1Card.dispatchEvent(pointerEvent('pointerdown', { clientX: 100, target: c1Card }));
  dispatchWin(pointerEvent('pointermove', { clientX: 100 + g1.w + g2.w }));
  const dropSlot = findAll(et.videoTrack, (n) => n.classList?.contains('h3cet-drop-slot-indicator'))[0];
  assert.ok(dropSlot && !dropSlot.hidden, 'drop slot indicator must appear during clip reorder');
  dispatchWin(pointerEvent('pointerup', { clientX: 100 + g1.w + g2.w }));
  assert.deepEqual(editor.state.boxes.map((b) => b.id), ['c2', 'c1'], 'clip reorder must commit on pointerup');

  // 3. Audio bar move, edge-trim, source-slip, click-to-popover, and Arrow key nudge
  const audioBar = findAll(et.audioTrack, (n) => n.classList?.contains('h3cet-audio-clip'))[0];
  assert.ok(audioBar);
  const rightAudioHandle = findAll(audioBar, (n) => n.dataset?.audioEdge === 'right')[0];
  assert.ok(rightAudioHandle, 'audio bar must render trim handles');
  // Click without drag still opens audio popover
  audioBar.dispatchEvent(pointerEvent('pointerdown', { clientX: 50, target: audioBar }));
  dispatchWin(pointerEvent('pointerup', { clientX: 51 }));
  audioBar.click();
  assert.ok(et._activePopover, 'clicking audio bar without dragging must still open audio popover');
  et._closeSubPopover();

  // Drag audio bar body to move
  const beforeStart = editor.state.audio_clips[0].start;
  audioBar.dispatchEvent(pointerEvent('pointerdown', { clientX: 50, target: audioBar }));
  dispatchWin(pointerEvent('pointermove', { clientX: 250, altKey: true }));
  dispatchWin(pointerEvent('pointerup', { clientX: 250, altKey: true }));
  assert.ok(editor.state.audio_clips[0].start > beforeStart, 'dragging audio bar body must move audio start');

  // ArrowLeft nudges audio timing by -1 frame
  const afterMoveStart = editor.state.audio_clips[0].start;
  const liveAudioSelect = findAll(et.audioTrack, (n) => n.classList?.contains('h3cet-audio-select'))[0];
  liveAudioSelect.dispatchEvent({ type: 'keydown', key: 'ArrowLeft', target: liveAudioSelect, preventDefault() {}, stopPropagation() {} });
  assert.ok(editor.state.audio_clips[0].start < afterMoveStart, 'ArrowLeft must nudge audio timing earlier');

  // Audio right-edge trim and Shift+Drag source-slip
  const audioBeforeTrim = { ...editor.state.audio_clips[0] };
  const rightHandleLive = findAll(et.audioTrack, (n) => n.dataset?.audioEdge === 'right')[0];
  rightHandleLive.dispatchEvent(pointerEvent('pointerdown', { clientX: 200, currentTarget: rightHandleLive }));
  dispatchWin(pointerEvent('pointermove', { clientX: 260, altKey: true }));
  dispatchWin(pointerEvent('pointerup', { clientX: 260, altKey: true }));
  assert.ok(editor.state.audio_clips[0].duration > audioBeforeTrim.duration, 'dragging right audio handle must trim duration');

  const srcBeforeSlip = editor.state.audio_clips[0].source_start;
  const audioBarForSlip = findAll(et.audioTrack, (n) => n.classList?.contains('h3cet-audio-clip'))[0];
  audioBarForSlip.dispatchEvent(pointerEvent('pointerdown', { clientX: 100, shiftKey: true, target: audioBarForSlip }));
  dispatchWin(pointerEvent('pointermove', { clientX: 160, shiftKey: true }));
  dispatchWin(pointerEvent('pointerup', { clientX: 160, shiftKey: true }));
  assert.ok(editor.state.audio_clips[0].source_start > srcBeforeSlip, 'Shift+Drag on audio bar must slip source_start');

  // 4. Ruler range: single-bound In mark, then full range with bracket, 17f ticks, and draggable handles
  editor.setRangeIn(12);
  et.render();
  const singleIn = findAll(et.rulerBgLayer, (n) => n.dataset?.rangeEdge === 'in')[0];
  assert.ok(singleIn, 'single-bound In mark must render in expanded ruler');

  editor.setRangeOut(54);
  et.render();
  const bracket = findAll(et.rulerBgLayer, (n) => n.classList?.contains('h3cet-range-bracket'))[0];
  const ticks = findAll(et.rulerBgLayer, (n) => n.classList?.contains('h3cet-snapped-tick'));
  const inHandle = findAll(et.rulerBgLayer, (n) => n.dataset?.rangeHandle === 'in')[0];
  const outHandle = findAll(et.rulerBgLayer, (n) => n.dataset?.rangeHandle === 'out')[0];
  assert.ok(bracket, 'full range must render clip-spanning bracket');
  assert.equal(ticks.length, 2, 'full clip range must render 17f start/end snapped ticks');
  assert.ok(inHandle && outHandle, 'full range must render draggable In and Out handles');

  // Drag Out handle right
  outHandle.dispatchEvent(pointerEvent('pointerdown', { clientX: 300, currentTarget: outHandle }));
  dispatchWin(pointerEvent('pointermove', { clientX: 380, altKey: true }));
  dispatchWin(pointerEvent('pointerup', { clientX: 380, altKey: true }));
  assert.ok(editor.rangeOut > 54, 'dragging Out handle must update editor.rangeOut');

  // 5. promptDraftsReady() === false and readOnly guards block range handle drags
  const draftLockedOut = editor.rangeOut;
  editor.promptDraftsReady = () => false;
  et.render();
  const draftHandle = findAll(et.rulerBgLayer, (n) => n.dataset?.rangeHandle === 'out')[0];
  draftHandle.dispatchEvent(pointerEvent('pointerdown', { clientX: 300, currentTarget: draftHandle }));
  dispatchWin(pointerEvent('pointermove', { clientX: 400, altKey: true }));
  dispatchWin(pointerEvent('pointerup', { clientX: 400, altKey: true }));
  assert.equal(editor.rangeOut, draftLockedOut, 'promptDraftsReady() === false must block range handle drags');
  editor.promptDraftsReady = () => true;

  Object.defineProperty(editor, 'readOnly', { configurable: true, get: () => ['Locked'] });
  const lockedOut = editor.rangeOut;
  et.render();
  const lockedHandle = findAll(et.rulerBgLayer, (n) => n.dataset?.rangeHandle === 'out')[0];
  lockedHandle.dispatchEvent(pointerEvent('pointerdown', { clientX: 300, currentTarget: lockedHandle }));
  dispatchWin(pointerEvent('pointermove', { clientX: 400, altKey: true }));
  dispatchWin(pointerEvent('pointerup', { clientX: 400, altKey: true }));
  assert.equal(editor.rangeOut, lockedOut, 'readOnly must block range handle drags');
});

test('resolveSnapFrame snaps both leftward and rightward targets cleanly', () => {
  const state = {
    version: 1,
    prompt: '',
    boxes: [{ id: 'c1', frames: 90, prompt: '', seed: 1, cut: true }],
    markers: [{ id: 'm1', frame: 80, label: 'Hit' }],
  };
  const rightSnap = resolveSnapFrame(state, 78, { tolerance: 5, includeClipEdges: false });
  assert.equal(rightSnap.frame, 80, 'resolveSnapFrame must snap rightward to marker at 80');
  assert.equal(rightSnap.guide, 80);
  assert.equal(rightSnap.guideKind, 'marker');

  const leftSnap = resolveSnapFrame(state, 82, { tolerance: 5, includeClipEdges: false });
  assert.equal(leftSnap.frame, 80, 'resolveSnapFrame must snap leftward to marker at 80');
  assert.equal(leftSnap.guide, 80);
});

test('Compact Timeline: capture-phase Escape cancel, playhead/marker/beat snap with Alt bypass, and zero per-move renderTrack rebuilds', () => {
  const { dispatchWin } = setupDom();
  const state = {
    version: 1,
    prompt: '',
    boxes: [
      { id: 'c1', frames: 90, trim_in: 10, trim_out: 70, prompt: 'A', seed: 1, cut: true },
      { id: 'c2', frames: 90, trim_in: 10, trim_out: 80, prompt: 'B', seed: 2, cut: true },
      { id: 'c3', frames: 90, prompt: 'C', seed: 3, cut: true },
    ],
    markers: [{ id: 'm1', frame: 50, label: 'M1' }],
  };
  const { editor, getUndoCount } = makeEditor(state, {
    status: {
      boxes: {
        c1: { status: 'done', frames: 90, video: { file: 'c1.mp4' } },
        c2: { status: 'done', frames: 90, video: { file: 'c2.mp4' } },
        c3: { status: 'pending' },
      },
    },
  });
  const span = editor.defaultSpan();
  editor.trackEl.getBoundingClientRect = () => ({ left: 0, top: 0, right: span, bottom: 54, width: span, height: 54 });
  editor.audioLanes.snapInput.checked = true;
  editor.audioLanes.beatFrames = () => [110];
  editor.playheadFrame = 155;
  editor.renderTrack();

  // nearestSnapPoint includes playheadFrame, markers, and beats
  assert.equal(editor.nearestSnapPoint(152, 5), 155, 'nearestSnapPoint must snap to playheadFrame');
  assert.equal(editor.nearestSnapPoint(48, 5), 50, 'nearestSnapPoint must snap to marker');
  assert.equal(editor.nearestSnapPoint(108, 5), 110, 'nearestSnapPoint must snap to beat when snapping is active');

  let renderTrackCalls = 0;
  const origRenderTrack = editor.renderTrack.bind(editor);
  editor.renderTrack = (...args) => {
    renderTrackCalls += 1;
    return origRenderTrack(...args);
  };

  const dispatchEscape = () => {
    let prevented = false;
    let stopped = false;
    const evt = {
      type: 'keydown',
      key: 'Escape',
      preventDefault() { prevented = true; },
      stopPropagation() { stopped = true; },
    };
    dispatchWin(evt);
    return { prevented, stopped };
  };

  // 1. resizeStart: inline CSS preview during move, zero renderTrack during move, Escape cancels & stops propagation
  const boxes = findAll(editor.trackEl, (n) => n.classList?.contains('h3ct-box'));
  const c3El = boxes[2];
  const origC3Width = c3El.style.width;
  const c3Handle = findAll(c3El, (n) => n.classList?.contains('h3ct-handle'))[0];
  const undoBeforeResize = getUndoCount();
  c3Handle.dispatchEvent(pointerEvent('pointerdown', { clientX: 220, pointerId: 11 }));
  renderTrackCalls = 0;
  editor.trackEl.dispatchEvent(pointerEvent('pointermove', { clientX: 260, pointerId: 11, altKey: true }));
  assert.equal(renderTrackCalls, 0, 'resizeStart pointermove must not call renderTrack()');
  assert.notEqual(c3El.style.width, origC3Width, 'resizeStart must update inline style.width during pointermove');
  assert.equal(editor.state.boxes[2].frames, 90, 'resizeStart must not mutate state before onEnd');
  const escResize = dispatchEscape();
  assert.equal(escResize.prevented, true, 'Escape during resizeStart must preventDefault');
  assert.equal(escResize.stopped, true, 'Escape during resizeStart must stopPropagation before Studio.key()');
  assert.equal(c3El.style.width, origC3Width, 'Escape during resizeStart must restore original width');
  assert.equal(editor.state.boxes[2].frames, 90);
  assert.equal(getUndoCount(), undoBeforeResize, 'canceled resizeStart must not add undo steps');

  // 2. resizeStart snaps to playheadFrame unless Alt is held
  // c3 starts at 60 + 70 = 130, initial frames = 90 (end = 220). Place playhead at 186 -> target frames = 56 (grid-valid).
  editor.playheadFrame = 186;
  const c3Handle2 = findAll(editor.trackEl, (n) => n.classList?.contains('h3ct-box'))[2]
    .querySelector('.h3ct-handle');
  c3Handle2.dispatchEvent(pointerEvent('pointerdown', { clientX: 220, pointerId: 12 }));
  editor.trackEl.dispatchEvent(pointerEvent('pointermove', { clientX: 183, pointerId: 12, altKey: false }));
  editor.trackEl.dispatchEvent(pointerEvent('pointerup', { clientX: 183, pointerId: 12, altKey: false }));
  const expectedSnappedFrames = model.snapFrames(186 - 130, model.isFresh(editor.state, 2), 39, model.maxFrames(editor.state));
  assert.equal(editor.state.boxes[2].frames, expectedSnappedFrames, 'resizeStart must snap to playheadFrame');

  // 3. trimStart: zero renderTrack during move, Escape cancels & restores geometry, playhead snap + Alt bypass
  editor.playheadFrame = 45;
  const c1Box = findAll(editor.trackEl, (n) => n.classList?.contains('h3ct-box'))[0];
  const origC1Width = c1Box.style.width;
  const c1Right = findAll(c1Box, (n) => n.dataset?.trimEdge === 'right')[0];
  const undoBeforeTrim = getUndoCount();
  c1Right.dispatchEvent(pointerEvent('pointerdown', { clientX: 60, pointerId: 13 }));
  renderTrackCalls = 0;
  editor.trackEl.dispatchEvent(pointerEvent('pointermove', { clientX: 43, pointerId: 13 }));
  assert.equal(renderTrackCalls, 0, 'trimStart pointermove must not call renderTrack()');
  assert.notEqual(c1Box.style.width, origC1Width, 'trimStart must update inline style.width during pointermove');
  const escTrim = dispatchEscape();
  assert.equal(escTrim.stopped, true, 'Escape during trimStart must stopPropagation');
  assert.equal(c1Box.style.width, origC1Width, 'Escape during trimStart must restore original width');
  assert.equal(editor.state.boxes[0].trim_out, 70);
  assert.equal(getUndoCount(), undoBeforeTrim, 'canceled trimStart must not add undo steps');

  // Commit trimStart snapping to playheadFrame = 45 (c1 visible 60 -> 45, so trim_out 70 -> 55)
  editor.playheadFrame = 45;
  c1Right.dispatchEvent(pointerEvent('pointerdown', { clientX: 60, pointerId: 14 }));
  editor.trackEl.dispatchEvent(pointerEvent('pointermove', { clientX: 43, pointerId: 14, altKey: false }));
  editor.trackEl.dispatchEvent(pointerEvent('pointerup', { clientX: 43, pointerId: 14, altKey: false }));
  assert.equal(editor.state.boxes[0].trim_out, 55, 'trimStart must snap edge to playheadFrame (45 -> trim_out 55)');

  // Alt bypasses playhead snap on trimStart
  editor.playheadFrame = 55;
  const c1Right2 = findAll(editor.trackEl, (n) => n.classList?.contains('h3ct-box'))[0]
    .querySelector('[data-trim-edge="right"]');
  c1Right2.dispatchEvent(pointerEvent('pointerdown', { clientX: 45, pointerId: 15 }));
  editor.trackEl.dispatchEvent(pointerEvent('pointermove', { clientX: 52, pointerId: 15, altKey: true }));
  editor.trackEl.dispatchEvent(pointerEvent('pointerup', { clientX: 52, pointerId: 15, altKey: true }));
  assert.equal(editor.state.boxes[0].trim_out, 62, 'Alt must bypass playhead snap during trimStart');

  // 4. slipStart: zero renderTrack during move, Escape cancels cleanly without mutating state
  const c1SlipBox = findAll(editor.trackEl, (n) => n.classList?.contains('h3ct-box'))[0];
  const snapTrimIn = editor.state.boxes[0].trim_in;
  const snapTrimOut = editor.state.boxes[0].trim_out;
  const undoBeforeSlip = getUndoCount();
  c1SlipBox.dispatchEvent(pointerEvent('pointerdown', { clientX: 25, pointerId: 16, shiftKey: true }));
  renderTrackCalls = 0;
  editor.trackEl.dispatchEvent(pointerEvent('pointermove', { clientX: 33, pointerId: 16, shiftKey: true }));
  assert.equal(renderTrackCalls, 0, 'slipStart pointermove must not call renderTrack()');
  const escSlip = dispatchEscape();
  assert.equal(escSlip.stopped, true, 'Escape during slipStart must stopPropagation');
  assert.equal(editor.state.boxes[0].trim_in, snapTrimIn);
  assert.equal(editor.state.boxes[0].trim_out, snapTrimOut);
  assert.equal(getUndoCount(), undoBeforeSlip, 'canceled slipStart must not add undo steps');

  // 5. slideStart: zero renderTrack during move, Escape cancels cleanly, and snaps seam to playheadFrame with Alt bypass
  // Current c1 visible = 62 - 10 = 52 (seam at 52). Set playhead at 57.
  editor.playheadFrame = 57;
  const seam = findAll(editor.trackEl, (n) => n.classList?.contains('h3ct-seam-handle'))[0];
  const origSeamLeft = seam.style.left;
  const undoBeforeSlide = getUndoCount();
  seam.dispatchEvent(pointerEvent('pointerdown', { clientX: 52, pointerId: 17, shiftKey: true }));
  renderTrackCalls = 0;
  editor.trackEl.dispatchEvent(pointerEvent('pointermove', { clientX: 55, pointerId: 17, shiftKey: true }));
  assert.equal(renderTrackCalls, 0, 'slideStart pointermove must not call renderTrack()');
  assert.notEqual(seam.style.left, origSeamLeft, 'slideStart must update seam inline style.left during pointermove');
  const escSlide = dispatchEscape();
  assert.equal(escSlide.stopped, true, 'Escape during slideStart must stopPropagation');
  assert.equal(seam.style.left, origSeamLeft, 'Escape during slideStart must restore seam position');
  assert.equal(editor.state.boxes[0].trim_out, 62);
  assert.equal(getUndoCount(), undoBeforeSlide, 'canceled slideStart must not add undo steps');

  // Commit slideStart snapping seam from 52 -> playhead 57 (delta = +5)
  seam.dispatchEvent(pointerEvent('pointerdown', { clientX: 52, pointerId: 18, shiftKey: true }));
  editor.trackEl.dispatchEvent(pointerEvent('pointermove', { clientX: 55, pointerId: 18, shiftKey: true, altKey: false }));
  editor.trackEl.dispatchEvent(pointerEvent('pointerup', { clientX: 55, pointerId: 18, shiftKey: true, altKey: false }));
  assert.equal(editor.state.boxes[0].trim_out, 67, 'slideStart must snap shared seam to playheadFrame (52 -> 57, delta +5)');
  assert.equal(editor.state.boxes[1].trim_in, 15, 'slideStart must slide right clip trim_in in lockstep');
});

test('AudioLanes.drag: 4px threshold, zero per-move renderLanes rebuilds, resolveSnap with Alt bypass, and Escape cancel', () => {
  const { dispatchWin } = setupDom();
  const state = {
    version: 1,
    prompt: '',
    boxes: [{ id: 'c1', frames: 200, prompt: 'A', seed: 1, cut: true }],
    markers: [{ id: 'm1', frame: 60, label: 'Hit' }],
    audio_clips: [
      { slot: 'audio1', title: 'Track', start: 0, duration: 2, source_start: 0.5, source_duration: 6, peaks: [0.5, 0.8] },
    ],
  };
  const { editor, getUndoCount } = makeEditor(state);
  const lanes = editor.audioLanes;
  lanes.span = 200;
  lanes.laneTrackWidth = () => lanes.span; // 1px = 1 frame
  lanes.render(200);

  let renderLanesCalls = 0;
  const origRenderLanes = lanes.renderLanes.bind(lanes);
  lanes.renderLanes = (...args) => {
    renderLanesCalls += 1;
    return origRenderLanes(...args);
  };

  const clipEl = findAll(lanes.lanes, (n) => n.classList?.contains('h3ct-audio-clip'))[0];
  assert.ok(clipEl);
  const origLeft = clipEl.style.left;
  const origWidth = clipEl.style.width;

  // 1. Sub-threshold move (< 4px) on body does not start drag or mutate clip
  const undoBeforeClick = getUndoCount();
  let downPrevented = false;
  clipEl.dispatchEvent(pointerEvent('pointerdown', {
    clientX: 10,
    pointerId: 21,
    preventDefault() { downPrevented = true; },
  }));
  assert.equal(downPrevented, false, 'thresholded audio body pointerdown must not call preventDefault()');
  lanes.root.dispatchEvent(pointerEvent('pointermove', { clientX: 12, pointerId: 21 }));
  lanes.root.dispatchEvent(pointerEvent('pointerup', { clientX: 12, pointerId: 21 }));
  assert.equal(editor.state.audio_clips[0].start, 0, 'sub-4px audio body move must not move clip');
  assert.equal(getUndoCount(), undoBeforeClick, 'sub-4px click must not add undo steps');

  // 2. Dragging >= 4px updates inline style.left with zero renderLanes() calls and cancels cleanly on Escape
  clipEl.dispatchEvent(pointerEvent('pointerdown', { clientX: 10, pointerId: 22 }));
  renderLanesCalls = 0;
  lanes.root.dispatchEvent(pointerEvent('pointermove', { clientX: 68, pointerId: 22 }));
  assert.equal(renderLanesCalls, 0, 'AudioLanes.drag pointermove must not call renderLanes()');
  assert.notEqual(clipEl.style.left, origLeft, 'AudioLanes.drag must update inline style.left during pointermove');
  assert.equal(editor.state.audio_clips[0].start, 0, 'AudioLanes.drag must not mutate clip state before onEnd');
  let escStopped = false;
  dispatchWin({ type: 'keydown', key: 'Escape', preventDefault() {}, stopPropagation() { escStopped = true; } });
  assert.equal(escStopped, true, 'Escape during AudioLanes.drag must stopPropagation before Studio.key()');
  assert.equal(clipEl.style.left, origLeft, 'Escape during AudioLanes.drag must restore inline style.left');
  assert.equal(clipEl.style.width, origWidth, 'Escape during AudioLanes.drag must restore inline style.width');
  assert.equal(editor.state.audio_clips[0].start, 0);
  assert.equal(getUndoCount(), undoBeforeClick, 'canceled AudioLanes.drag must not add undo steps');

  // 3. Move drag snaps to marker at frame 60 (60 / 24 = 2.5s), and Alt bypasses snapping
  clipEl.dispatchEvent(pointerEvent('pointerdown', { clientX: 10, pointerId: 23 }));
  renderLanesCalls = 0;
  lanes.root.dispatchEvent(pointerEvent('pointermove', { clientX: 67, pointerId: 23, altKey: false })); // dx = 57 -> snaps to marker 60
  assert.equal(renderLanesCalls, 0);
  lanes.root.dispatchEvent(pointerEvent('pointerup', { clientX: 67, pointerId: 23, altKey: false }));
  assert.equal(Math.round(editor.state.audio_clips[0].start * model.FPS), 60, 'AudioLanes move drag must snap to marker at frame 60');

  // Alt bypasses snapping to marker 60
  const clipEl2 = findAll(lanes.lanes, (n) => n.classList?.contains('h3ct-audio-clip'))[0];
  editor.playheadFrame = 80;
  clipEl2.dispatchEvent(pointerEvent('pointerdown', { clientX: 60, pointerId: 24 }));
  lanes.root.dispatchEvent(pointerEvent('pointermove', { clientX: 77, pointerId: 24, altKey: true })); // dx = +17 -> frame 77 (not 80)
  lanes.root.dispatchEvent(pointerEvent('pointerup', { clientX: 77, pointerId: 24, altKey: true }));
  assert.equal(Math.round(editor.state.audio_clips[0].start * model.FPS), 77, 'Alt must bypass snapping in AudioLanes.drag');

  // 4. Trim handle responds immediately (0px threshold) and updates inline style.width without renderLanes()
  const clipEl3 = findAll(lanes.lanes, (n) => n.classList?.contains('h3ct-audio-clip'))[0];
  const rightHandle = findAll(clipEl3, (n) => n.dataset?.audioEdge === 'right')[0];
  assert.ok(rightHandle);
  const beforeDur = editor.state.audio_clips[0].duration;
  const origTrimWidth = clipEl3.style.width;
  rightHandle.dispatchEvent(pointerEvent('pointerdown', { clientX: 125, pointerId: 25 }));
  renderLanesCalls = 0;
  lanes.root.dispatchEvent(pointerEvent('pointermove', { clientX: 127, pointerId: 25, altKey: true })); // dx = 2px (< 4px)
  assert.equal(renderLanesCalls, 0, 'AudioLanes trim pointermove must not call renderLanes()');
  assert.notEqual(clipEl3.style.width, origTrimWidth, 'AudioLanes trim handle must respond immediately (0px threshold)');
  lanes.root.dispatchEvent(pointerEvent('pointerup', { clientX: 127, pointerId: 25, altKey: true }));
  assert.ok(editor.state.audio_clips[0].duration > beforeDur, 'AudioLanes right trim handle must commit 2px drag');
});

test('TrackEditor: 4px threshold restores Shift+click selection on rendered trimmed clips and slideDrag snaps via resolveSnapFrame', () => {
  setupDom();
  const state = {
    version: 1,
    prompt: '',
    tracks: [
      { id: 'v1', type: 'video', name: 'Video 1' },
      { id: 'v2', type: 'video', name: 'Video 2' },
    ],
    boxes: [
      { id: 'c1', track: 'v1', start: 0, frames: 90, trim_in: 5, trim_out: 65, prompt: 'A', seed: 1, cut: true },
      { id: 'c2', track: 'v1', start: 60, frames: 90, trim_in: 10, trim_out: 80, prompt: 'B', seed: 2, cut: true },
      { id: 'c3', track: 'v2', start: 68, frames: 60, prompt: 'C', seed: 3, cut: true },
    ],
    markers: [{ id: 'm1', frame: 54, label: 'M1' }],
  };
  const { editor } = makeEditor(state, {
    status: {
      boxes: {
        c1: { status: 'done', frames: 90, video: { file: 'c1.mp4' } },
        c2: { status: 'done', frames: 90, video: { file: 'c2.mp4' } },
        c3: { status: 'pending' },
      },
    },
  });
  editor.trackEditor.expanded = true;
  editor.trackEditor.render(200);

  const v1Row = findAll(editor.trackEditor.rows, (n) => n.dataset?.track === 'v1')[0];
  const v1Body = v1Row.children[1];
  v1Body.getBoundingClientRect = () => ({ left: 0, top: 0, right: 200, bottom: 48, width: 200, height: 48 });
  const c1El = findAll(v1Body, (n) => n.dataset?.boxId === 'c1')[0];
  const c2El = findAll(v1Body, (n) => n.dataset?.boxId === 'c2')[0];
  assert.ok(c1El && c2El);

  // 1. Shift+click on rendered trimmed clip c2 with < 4px movement selects range and never mounts .h3ct-slip-preview
  editor.select(0);
  let shiftDownPrevented = false;
  c2El.dispatchEvent(pointerEvent('pointerdown', {
    clientX: 80,
    pointerId: 31,
    shiftKey: true,
    preventDefault() { shiftDownPrevented = true; },
  }));
  assert.equal(shiftDownPrevented, false, 'Shift+pointerdown on trimmed clip must defer preventDefault until 4px threshold');
  assert.equal(c2El.classList.contains('is-slipping'), false, 'must not add .is-slipping on pointerdown');
  assert.equal(findAll(c2El, (n) => n.classList?.contains('h3ct-slip-preview')).length, 0, 'must not mount .h3ct-slip-preview on pointerdown');
  c2El.dispatchEvent(pointerEvent('pointermove', { clientX: 82, pointerId: 31, shiftKey: true }));
  assert.equal(findAll(c2El, (n) => n.classList?.contains('h3ct-slip-preview')).length, 0, 'must not mount .h3ct-slip-preview under 4px movement');
  c2El.dispatchEvent(pointerEvent('pointerup', { clientX: 82, pointerId: 31, shiftKey: true }));
  c2El.dispatchEvent({ type: 'click', button: 0, shiftKey: true, preventDefault() {}, stopPropagation() {} });
  assert.deepEqual([...editor.selectedIds].sort(), ['c1', 'c2'], 'Shift+click under 4px must select clip range');

  // 2. Plain body click (< 4px) on c2 does not call preventDefault or mount snap guide
  let bodyDownPrevented = false;
  c2El.dispatchEvent(pointerEvent('pointerdown', {
    clientX: 80,
    pointerId: 32,
    preventDefault() { bodyDownPrevented = true; },
  }));
  assert.equal(bodyDownPrevented, false, 'body pointerdown must defer preventDefault until 4px threshold');
  c2El.dispatchEvent(pointerEvent('pointermove', { clientX: 82, pointerId: 32 }));
  assert.equal(findAll(v1Body, (n) => n.classList?.contains('h3ct-snap-guide')).length, 0, 'sub-4px body move must not mount snap guide');
  c2El.dispatchEvent(pointerEvent('pointerup', { clientX: 82, pointerId: 32 }));

  // 3. TrackEditor.slideDrag snaps shared seam (at 60) to other clip edge c3.start = 68, and Alt bypasses snapping
  editor.playheadFrame = 0;
  const seam = findAll(v1Body, (n) => n.classList?.contains('h3ct-seam-handle'))[0];
  assert.ok(seam);
  seam.dispatchEvent(pointerEvent('pointerdown', { clientX: 60, pointerId: 33, shiftKey: true }));
  seam.dispatchEvent(pointerEvent('pointermove', { clientX: 65, pointerId: 33, shiftKey: true, altKey: false })); // within 7px of c3.start=68
  const guide = findAll(v1Body, (n) => n.classList?.contains('h3ct-snap-guide'))[0];
  assert.ok(guide && !guide.hidden, 'slideDrag must show snap guide when snapping');
  seam.dispatchEvent(pointerEvent('pointerup', { clientX: 65, pointerId: 33, shiftKey: true, altKey: false }));
  assert.equal(editor.state.boxes[0].trim_out, 73, 'slideDrag must snap seam 60 -> 68 (+8) onto c3.start');
  assert.equal(editor.state.boxes[1].start, 68, 'slideDrag must align right clip start to snapped seam 68');

  // Alt bypasses snapping to marker at 54 / playhead
  editor.trackEditor.render(200);
  const v1Body2 = findAll(editor.trackEditor.rows, (n) => n.dataset?.track === 'v1')[0].children[1];
  v1Body2.getBoundingClientRect = () => ({ left: 0, top: 0, right: 200, bottom: 48, width: 200, height: 48 });
  editor.playheadFrame = 62;
  const seam2 = findAll(v1Body2, (n) => n.classList?.contains('h3ct-seam-handle'))[0];
  seam2.dispatchEvent(pointerEvent('pointerdown', { clientX: 68, pointerId: 34, shiftKey: true }));
  seam2.dispatchEvent(pointerEvent('pointermove', { clientX: 65, pointerId: 34, shiftKey: true, altKey: true })); // dx = -3 -> 65 (not 62)
  seam2.dispatchEvent(pointerEvent('pointerup', { clientX: 65, pointerId: 34, shiftKey: true, altKey: true }));
  assert.equal(editor.state.boxes[1].start, 65, 'Alt must bypass snapping during TrackEditor.slideDrag');
});
