import test from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from './fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import * as tracks from '../../web/h3c_tracks.mjs';
import { ExpandedTimeline } from '../../web/h3c_expanded_timeline.mjs';
import { TimelineHistory } from '../../web/h3c_history.mjs';
import {
  CHARACTER_SHORTCUTS,
  DEFAULT_KEYMAP,
  STUDIO_SHORTCUTS,
  matchesActionShortcut,
  resolvePrefsInput,
} from '../../web/h3c_shortcuts.mjs';

function setupDom() {
  installDom();
  const body = document.createElement('body');
  document.body = body;
  document.documentElement = document.createElement('html');
  globalThis.window = document.createElement('div');
  const proto = Object.getPrototypeOf(document.createElement('div'));
  proto.getBoundingClientRect ??= () => ({ left: 0, top: 0, right: 200, bottom: 120, width: 200, height: 120 });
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
    for (let cur = this; cur; cur = cur.parentNode) {
      if (cur.matches?.(selector)) return cur;
    }
    return null;
  };
  proto.setPointerCapture ??= () => {};
  proto.releasePointerCapture ??= () => {};
}

function makePointerEvent(type, { clientX = 0, clientY = 0, button = 0, altKey = false, shiftKey = false, target = null } = {}) {
  return {
    type,
    pointerId: 1,
    button,
    clientX,
    clientY,
    altKey,
    shiftKey,
    ctrlKey: false,
    metaKey: false,
    target,
    currentTarget: target,
    preventDefault() {},
    stopPropagation() {},
  };
}

function makeMockExpandedTimeline(rawState, { renderedIds = null } = {}) {
  setupDom();
  let state = model.parseState(JSON.stringify(rawState));
  const toasts = [];
  let commits = 0;
  let undoSteps = 0;

  let et = null;
  const history = new TimelineHistory({
    read: () => JSON.stringify(state),
    identity: () => 'proj-1',
    apply: (text) => {
      state = model.parseState(text);
      et?.render?.();
    },
    notify: () => {},
    group: () => null,
    flush: () => {},
  });

  const renderedSet = new Set(renderedIds ?? state.boxes.map((b) => b.id));
  const editor = {
    get state() { return state; },
    set state(next) { state = next; },
    selected: 0,
    picked: null,
    readOnly: [],
    zoom: 1,
    playheadFrame: null,
    audioLanes: [],
    statusOf(box) {
      return renderedSet.has(box.id) ? { status: 'done', frames: box.frames } : { status: 'pending' };
    },
    isClipRendered(idx) {
      const b = state.boxes[idx];
      return Boolean(b && renderedSet.has(b.id));
    },
    select(idx) { this.selected = idx; },
    selectClip(idx) { this.selected = idx; },
    commit() {
      commits += 1;
      history.capture();
    },
    host: {
      showToast(msg) { toasts.push(msg); },
      undoStep() { undoSteps += 1; },
      context() { return 39; },
      maxFrames() { return 362; },
      shortcutMode() { return 'single'; },
      getShortcutPrefs() { return resolvePrefsInput({ mode: 'single' }); },
    },
  };

  et = new ExpandedTimeline(editor);
  document.body.append(et.root);
  et.setActive(true);
  et.render();

  const undo = () => {
    const before = history.index;
    history.undo();
    return history.index < before;
  };

  return { et, editor, toasts, getState: () => state, getCommits: () => commits, history, undo };
}

test('model.slideSeam supports speed-retimed and reversed clips while preserving total duration and tracks alignment', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1', 'timeline-tracks-1'],
    tracks: [{ id: 'v1', name: 'V1', type: 'video' }],
    boxes: [
      { id: 'c1', track: 'v1', start: 0, frames: 60, exact: true, speed: 0.5, trim_in: 5, trim_out: 45, prompt: 'A' },
      { id: 'c2', track: 'v1', start: 80, frames: 60, exact: true, reverse: true, trim_in: 10, trim_out: 50, prompt: 'B' },
    ],
  }));
  // c1 visible: retimed(40, 0.5) = 80; c2 visible: retimed(40, 1) = 40; total = 120
  assert.equal(model.visibleFrames(state, 0), 80);
  assert.equal(model.visibleFrames(state, 1), 40);

  // Roll +6 timeline frames right: c1 (+3 src frames at 0.5x => +6 vis), c2 reversed (left edge is trim_out, -6 src frames => -6 vis)
  const res = model.slideSeam(state, 0, 1, 6);
  assert.equal(res.delta, 6);
  assert.equal(state.boxes[0].trim_in, 5);
  assert.equal(state.boxes[0].trim_out, 48);
  assert.equal(state.boxes[1].trim_in, 10);
  assert.equal(state.boxes[1].trim_out, 44);
  assert.equal(model.visibleFrames(state, 0), 86);
  assert.equal(model.visibleFrames(state, 1), 34);
  assert.equal(state.boxes[1].start, 86);
  assert.equal(model.visibleFrames(state, 0) + model.visibleFrames(state, 1), 120);

  // Odd delta (+3) with 0.5x left clip snaps cleanly to +2 so total duration stays exact
  const res2 = model.slideSeam(state, 0, 1, 3);
  assert.equal(res2.delta, 2);
  assert.equal(model.visibleFrames(state, 0) + model.visibleFrames(state, 1), 120);
  assert.equal(state.boxes[1].start, model.visibleFrames(state, 0));
});

test('model.slideClip moves middle clip and trims left/right neighbors reciprocally without altering middle trim or total duration', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1', 'timeline-tracks-1'],
    tracks: [{ id: 'v1', name: 'V1', type: 'video' }],
    boxes: [
      { id: 'c1', track: 'v1', start: 0, frames: 60, exact: true, trim_in: 0, trim_out: 40, prompt: 'Left' },
      { id: 'c2', track: 'v1', start: 40, frames: 50, exact: true, trim_in: 5, trim_out: 35, prompt: 'Mid' },
      { id: 'c3', track: 'v1', start: 70, frames: 60, exact: true, trim_in: 15, trim_out: 55, prompt: 'Right' },
    ],
  }));
  const totalBefore = model.visibleFrames(state, 0) + model.visibleFrames(state, 1) + model.visibleFrames(state, 2);
  assert.equal(totalBefore, 110);

  // Slide middle clip +10 frames later
  const res = model.slideClip(state, 1, 10);
  assert.equal(res.delta, 10);
  assert.equal(state.boxes[0].trim_out, 50);
  assert.equal(state.boxes[1].start, 50);
  assert.equal(state.boxes[1].trim_in, 5);
  assert.equal(state.boxes[1].trim_out, 35);
  assert.equal(state.boxes[2].start, 80);
  assert.equal(state.boxes[2].trim_in, 25);
  assert.equal(model.visibleFrames(state, 0) + model.visibleFrames(state, 1) + model.visibleFrames(state, 2), totalBefore);

  // Slide back -25 frames (clamped by right neighbor headroom trim_in=25 -> 0)
  const resBack = model.slideClip(state, 1, -30);
  assert.equal(resBack.delta, -25);
  assert.equal(state.boxes[0].trim_out, 25);
  assert.equal(state.boxes[1].start, 25);
  assert.equal(state.boxes[2].start, 55);
  assert.equal(state.boxes[2].trim_in, undefined); // normalized to 0
  assert.equal(model.visibleFrames(state, 0) + model.visibleFrames(state, 1) + model.visibleFrames(state, 2), totalBefore);

  // First or last clip cannot slide (missing neighbor)
  assert.throws(() => model.slideClip(state, 0, 5), /adjacent left and right/i);
  assert.throws(() => model.slideClip(state, 2, -5), /adjacent left and right/i);

  // Locked track rejects slideClip
  tracks.setTrackLocked(state, 'v1', true);
  assert.throws(() => model.slideClip(state, 1, 5), /locked/i);
});

test('toggleTrimMode shortcut (T) respects SHORTCUT_MODES, avoids Shift+T conflict, and appears in STUDIO_SHORTCUTS', () => {
  assert.ok(CHARACTER_SHORTCUTS.toggleTrimMode, 'CHARACTER_SHORTCUTS registers toggleTrimMode');
  assert.ok(DEFAULT_KEYMAP.toggleTrimMode, 'DEFAULT_KEYMAP registers toggleTrimMode');
  const helpItem = STUDIO_SHORTCUTS.flatMap((g) => g.items).find((it) => it.action === 'toggleTrimMode');
  assert.ok(helpItem, 'STUDIO_SHORTCUTS lists toggleTrimMode');
  assert.deepEqual(helpItem.keys, ['T']);

  const singlePrefs = resolvePrefsInput({ mode: 'single' });
  const modPrefs = resolvePrefsInput({ mode: 'modifier' });
  const offPrefs = resolvePrefsInput({ mode: 'off' });

  const plainT = { key: 't', code: 'KeyT', shiftKey: false, altKey: false, ctrlKey: false, metaKey: false };
  const shiftT = { key: 'T', code: 'KeyT', shiftKey: true, altKey: false, ctrlKey: false, metaKey: false };
  const altShiftY = { key: 'Y', code: 'KeyY', shiftKey: true, altKey: true, ctrlKey: false, metaKey: false };

  assert.equal(matchesActionShortcut(plainT, 'toggleTrimMode', singlePrefs, 'studio'), true);
  assert.equal(matchesActionShortcut(plainT, 'jumpTimecode', singlePrefs, 'studio'), false);
  assert.equal(matchesActionShortcut(shiftT, 'toggleTrimMode', singlePrefs, 'studio'), false);
  assert.equal(matchesActionShortcut(shiftT, 'jumpTimecode', singlePrefs, 'studio'), true);

  assert.equal(matchesActionShortcut(plainT, 'toggleTrimMode', modPrefs, 'studio'), false);
  assert.equal(matchesActionShortcut(altShiftY, 'toggleTrimMode', modPrefs, 'studio'), true);

  assert.equal(matchesActionShortcut(plainT, 'toggleTrimMode', offPrefs, 'studio'), false);
});

test('ExpandedTimeline Trim Mode toggle, hit-zone dispatch, and unrendered/frozen exclusion', () => {
  const { et } = makeMockExpandedTimeline({
    version: 1,
    requires: ['clip-edits-1', 'timeline-tracks-1'],
    tracks: [{ id: 'v1', name: 'V1', type: 'video' }],
    boxes: [
      { id: 'c1', track: 'v1', start: 0, frames: 60, exact: true, trim_out: 40, prompt: 'A' },
      { id: 'c2', track: 'v1', start: 40, frames: 60, exact: true, trim_in: 10, trim_out: 50, prompt: 'B' },
      { id: 'c3', track: 'v1', start: 80, frames: 60, exact: true, trim_in: 10, prompt: 'C' },
      { id: 'c4', track: 'v1', start: 130, frames: 48, exact: true, freeze: { source_take: 'T1', source_frame: 0, frames: 48 }, prompt: 'Frozen' },
      { id: 'c5', track: 'v1', start: 178, frames: 39, prompt: 'Unrendered' },
    ],
  }, { renderedIds: ['c1', 'c2', 'c3', 'c4'] });

  assert.equal(et.isTrimMode(), false);
  assert.equal(et.trimModeBtn.getAttribute('aria-pressed'), 'false');

  et.toggleTrimMode();
  assert.equal(et.isTrimMode(), true);
  assert.equal(et.trimModeBtn.getAttribute('aria-pressed'), 'true');
  assert.equal(et.root.classList.contains('is-trim-mode'), true);

  const midCard = et._videoNodes.get('c2').card;
  midCard.getBoundingClientRect = () => ({ left: 100, top: 50, right: 300, bottom: 170, width: 200, height: 120 });

  // Near left seam -> Roll (0, 1)
  assert.deepEqual(
    et._resolveTrimHitZone({ clientX: 105, clientY: 80, shiftKey: false }, 1, midCard),
    { mode: 'roll', leftIndex: 0, rightIndex: 1 },
  );
  // Near right seam -> Roll (1, 2)
  assert.deepEqual(
    et._resolveTrimHitZone({ clientX: 295, clientY: 80, shiftKey: false }, 1, midCard),
    { mode: 'roll', leftIndex: 1, rightIndex: 2 },
  );
  // Upper clip body -> Slip
  assert.deepEqual(
    et._resolveTrimHitZone({ clientX: 200, clientY: 75, shiftKey: false }, 1, midCard),
    { mode: 'slip', index: 1 },
  );
  // Lower clip body -> Slide
  assert.deepEqual(
    et._resolveTrimHitZone({ clientX: 200, clientY: 140, shiftKey: false }, 1, midCard),
    { mode: 'slide', index: 1, leftIndex: 0, rightIndex: 2 },
  );
  // Upper clip body + Shift -> Slide
  assert.deepEqual(
    et._resolveTrimHitZone({ clientX: 200, clientY: 75, shiftKey: true }, 1, midCard),
    { mode: 'slide', index: 1, leftIndex: 0, rightIndex: 2 },
  );
  // First clip lower body (no left neighbor) -> falls back to Slip
  const firstCard = et._videoNodes.get('c1').card;
  firstCard.getBoundingClientRect = () => ({ left: 0, top: 50, right: 100, bottom: 170, width: 100, height: 120 });
  assert.deepEqual(
    et._resolveTrimHitZone({ clientX: 50, clientY: 140, shiftKey: false }, 0, firstCard),
    { mode: 'slip', index: 0 },
  );
  // Frozen and unrendered clips -> null
  assert.equal(et._resolveTrimHitZone({ clientX: 50, clientY: 80 }, 3, et._videoNodes.get('c4').card), null);
  assert.equal(et._resolveTrimHitZone({ clientX: 50, clientY: 80 }, 4, et._videoNodes.get('c5').card), null);
});

test('ExpandedTimeline Slip (Alt-drag & Trim Mode), Roll, Slide show live HUD, commit with single-step undo, and respect track locks', () => {
  const { et, toasts, getState, undo } = makeMockExpandedTimeline({
    version: 1,
    requires: ['clip-edits-1', 'timeline-tracks-1'],
    tracks: [{ id: 'v1', name: 'V1', type: 'video' }],
    boxes: [
      { id: 'c1', track: 'v1', start: 0, frames: 60, exact: true, trim_in: 0, trim_out: 40, prompt: 'A' },
      { id: 'c2', track: 'v1', start: 40, frames: 60, exact: true, trim_in: 10, trim_out: 50, prompt: 'B' },
      { id: 'c3', track: 'v1', start: 80, frames: 60, exact: true, trim_in: 15, trim_out: 55, prompt: 'C' },
    ],
  });

  // 1) Alt-drag Slip in default Select mode (Trim Mode OFF)
  const midCard = et._videoNodes.get('c2').card;
  const pxPerFrame = Math.max(0.5, (et._layout.geom.c2.w || 160) / 40);
  midCard.dispatchEvent(makePointerEvent('pointerdown', { clientX: 200, clientY: 70, altKey: true, target: midCard }));
  globalThis.window.dispatchEvent(makePointerEvent('pointermove', { clientX: 200 + Math.round(5 * pxPerFrame), clientY: 70 }));
  const slipReadout = et.canvasEl.childNodes.find((n) => n.classList?.contains?.('h3cet-drag-readout'));
  assert.ok(slipReadout && !slipReadout.hidden, 'Slip drag shows live delta HUD');
  assert.match(slipReadout.textContent, /^Slip \+5f · \[15, 55\)/);
  globalThis.window.dispatchEvent(makePointerEvent('pointerup', { clientX: 200 + Math.round(5 * pxPerFrame), clientY: 70 }));

  assert.equal(getState().boxes[1].trim_in, 15);
  assert.equal(getState().boxes[1].trim_out, 55);
  assert.equal(getState().boxes[1].start, 40);
  assert.equal(getState().boxes[2].start, 80);

  // Single-step undo reverts Slip
  assert.equal(undo(), true);
  assert.equal(getState().boxes[1].trim_in, 10);
  assert.equal(getState().boxes[1].trim_out, 50);

  // 2) Trim Mode Roll drag on seam between c1 and c2
  et.setTrimMode(true);
  const c2Card = et._videoNodes.get('c2').card;
  c2Card.getBoundingClientRect = () => ({ left: 100, top: 50, right: 300, bottom: 170, width: 200, height: 120 });
  const rollPxPerFrame = Math.max(0.5, (et._layout.geom.c1.w || 160) / 40);
  c2Card.dispatchEvent(makePointerEvent('pointerdown', { clientX: 104, clientY: 80, target: c2Card }));
  globalThis.window.dispatchEvent(makePointerEvent('pointermove', { clientX: 104 + Math.round(6 * rollPxPerFrame), clientY: 80 }));
  const rollReadout = et.canvasEl.childNodes.find((n) => n.classList?.contains?.('h3cet-drag-readout'));
  assert.ok(rollReadout && !rollReadout.hidden, 'Roll drag shows live delta HUD');
  assert.match(rollReadout.textContent, /^Roll \+6f · L\[0, 46\) R\[16, 50\)/);
  globalThis.window.dispatchEvent(makePointerEvent('pointerup', { clientX: 104 + Math.round(6 * rollPxPerFrame), clientY: 80 }));

  assert.equal(getState().boxes[0].trim_out, 46);
  assert.equal(getState().boxes[1].trim_in, 16);
  assert.equal(getState().boxes[1].start, 46);
  assert.equal(getState().boxes[2].start, 80);

  // Single-step undo reverts Roll
  assert.equal(undo(), true);
  assert.equal(getState().boxes[0].trim_out, 40);
  assert.equal(getState().boxes[1].trim_in, 10);
  assert.equal(getState().boxes[1].start, 40);

  // 3) Trim Mode Slide drag on lower half of c2
  const c2CardSlide = et._videoNodes.get('c2').card;
  c2CardSlide.getBoundingClientRect = () => ({ left: 100, top: 50, right: 300, bottom: 170, width: 200, height: 120 });
  const slidePxPerFrame = Math.max(0.5, (et._layout.geom.c2.w || 160) / 40);
  c2CardSlide.dispatchEvent(makePointerEvent('pointerdown', { clientX: 200, clientY: 145, target: c2CardSlide }));
  globalThis.window.dispatchEvent(makePointerEvent('pointermove', { clientX: 200 + Math.round(8 * slidePxPerFrame), clientY: 145 }));
  const slideReadout = et.canvasEl.childNodes.find((n) => n.classList?.contains?.('h3cet-drag-readout'));
  assert.ok(slideReadout && !slideReadout.hidden, 'Slide drag shows live delta HUD');
  assert.match(slideReadout.textContent, /^Slide \+8f · L\[0, 48\) R\[23, 55\)/);
  globalThis.window.dispatchEvent(makePointerEvent('pointerup', { clientX: 200 + Math.round(8 * slidePxPerFrame), clientY: 145 }));

  assert.equal(getState().boxes[0].trim_out, 48);
  assert.equal(getState().boxes[1].start, 48);
  assert.equal(getState().boxes[1].trim_in, 10);
  assert.equal(getState().boxes[1].trim_out, 50);
  assert.equal(getState().boxes[2].start, 88);
  assert.equal(getState().boxes[2].trim_in, 23);

  // Single-step undo reverts all 3 clips from Slide
  assert.equal(undo(), true);
  assert.equal(getState().boxes[0].trim_out, 40);
  assert.equal(getState().boxes[1].start, 40);
  assert.equal(getState().boxes[2].start, 80);
  assert.equal(getState().boxes[2].trim_in, 15);

  // 4) Locked track blocks Slip, Roll, and Slide and shows locked toast
  tracks.setTrackLocked(getState(), 'v1', true);
  et.render();
  const lockedCard = et._videoNodes.get('c2').card;
  lockedCard.getBoundingClientRect = () => ({ left: 100, top: 50, right: 300, bottom: 170, width: 200, height: 120 });
  const prevToasts = toasts.length;
  // Slip attempt
  lockedCard.dispatchEvent(makePointerEvent('pointerdown', { clientX: 200, clientY: 70, target: lockedCard }));
  // Roll attempt
  lockedCard.dispatchEvent(makePointerEvent('pointerdown', { clientX: 104, clientY: 80, target: lockedCard }));
  // Slide attempt
  lockedCard.dispatchEvent(makePointerEvent('pointerdown', { clientX: 200, clientY: 145, target: lockedCard }));
  assert.equal(toasts.length, prevToasts + 3);
  assert.ok(toasts.slice(prevToasts).every((m) => /locked/i.test(m)));
});

test('ExpandedTimeline Slip drag on reversed + speed-retimed clip delegates to timeline-space slip helpers', () => {
  const { et, getState } = makeMockExpandedTimeline({
    version: 1,
    requires: ['clip-edits-1', 'timeline-tracks-1'],
    tracks: [{ id: 'v1', name: 'V1', type: 'video' }],
    boxes: [
      { id: 'c1', track: 'v1', start: 0, frames: 80, exact: true, trim_in: 20, trim_out: 60, speed: 2, reverse: true, prompt: 'Rev 2x' },
    ],
  });

  // Visible duration = retimedFrames(40, 2) = 20f.
  // Dragging +4 timeline frames on a 2x reversed clip shifts source by -8 frames: [20, 60) -> [12, 52).
  et.setTrimMode(true);
  const card = et._videoNodes.get('c1').card;
  card.getBoundingClientRect = () => ({ left: 100, top: 50, right: 300, bottom: 170, width: 200, height: 120 });
  const pxPerFrame = Math.max(0.5, (et._layout.geom.c1.w || 160) / 20);
  card.dispatchEvent(makePointerEvent('pointerdown', { clientX: 200, clientY: 75, target: card }));
  globalThis.window.dispatchEvent(makePointerEvent('pointermove', { clientX: 200 + Math.round(4 * pxPerFrame), clientY: 75 }));
  const readout = et.canvasEl.childNodes.find((n) => n.classList?.contains?.('h3cet-drag-readout'));
  assert.ok(readout && !readout.hidden, 'Reversed Slip drag shows live delta HUD');
  assert.match(readout.textContent, /^Slip -8f · \[12, 52\)/);
  globalThis.window.dispatchEvent(makePointerEvent('pointerup', { clientX: 200 + Math.round(4 * pxPerFrame), clientY: 75 }));

  assert.equal(getState().boxes[0].trim_in, 12);
  assert.equal(getState().boxes[0].trim_out, 52);
});

test('sequential-mode Roll/Slide and active insert/flf2va bridge exclusion in both sequential and tracks modes', () => {
  // Sequential mode without bridges: Roll and Slide both work cleanly
  const seqState = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'c1', frames: 60, exact: true, trim_in: 0, trim_out: 40, prompt: 'A' },
      { id: 'c2', frames: 50, exact: true, trim_in: 5, trim_out: 35, prompt: 'B' },
      { id: 'c3', frames: 60, exact: true, trim_in: 15, trim_out: 55, prompt: 'C' },
    ],
  }));
  const rollRes = model.slideSeam(seqState, 0, 1, 5);
  assert.equal(rollRes.delta, 5);
  assert.equal(seqState.boxes[0].trim_out, 45);
  assert.equal(seqState.boxes[1].trim_in, 10);
  const slideRes = model.slideClip(seqState, 1, -5);
  assert.equal(slideRes.delta, -5);
  assert.equal(seqState.boxes[0].trim_out, 40);
  assert.equal(seqState.boxes[1].trim_in, 10);
  assert.equal(seqState.boxes[2].trim_in, 10);

  // Active insert and flf2va bridges block neighbors, slideSeam, and slideClip in BOTH sequential and tracks modes
  for (const useTracks of [false, true]) {
    for (const mode of ['insert', 'flf2va']) {
      const state = model.parseState(JSON.stringify({
        version: 1,
        requires: useTracks ? ['clip-edits-1', 'timeline-tracks-1'] : ['clip-edits-1'],
        ...(useTracks ? { tracks: [{ id: 'v1', name: 'V1', type: 'video' }] } : {}),
        boxes: [
          { id: 'c1', ...(useTracks ? { track: 'v1', start: 0 } : {}), frames: 60, exact: true, trim_out: 40, prompt: 'A' },
          { id: 'c2', ...(useTracks ? { track: 'v1', start: 40 } : {}), cut: true, frames: 60, exact: true, trim_in: 10, trim_out: 50, prompt: 'B' },
          { id: 'c3', ...(useTracks ? { track: 'v1', start: 80 } : {}), frames: 60, exact: true, trim_in: 10, prompt: 'C' },
        ],
        bridges: [
          { before: 'c2', mode, frames: 17, prompt: 'Bridge' },
        ],
      }));

      assert.deepEqual(model.findAdjacentNeighbors(state, 0), { leftIndex: null, rightIndex: null });
      assert.deepEqual(model.findAdjacentNeighbors(state, 1), { leftIndex: null, rightIndex: 2 });
      assert.throws(() => model.slideSeam(state, 0, 1, 5), /bridge/i);
      assert.throws(() => model.slideClip(state, 1, 5), /adjacent/i);

      // Bypassed bridge does NOT block adjacency or Roll/Slide
      state.bridges[0].bypass = true;
      assert.deepEqual(model.findAdjacentNeighbors(state, 1), { leftIndex: 0, rightIndex: 2 });
      assert.equal(model.slideSeam(state, 0, 1, 2).delta, 2);
    }

    // Zero-time replace bridge does NOT block adjacency
    const replaceState = model.parseState(JSON.stringify({
      version: 1,
      requires: useTracks ? ['clip-edits-1', 'timeline-tracks-1'] : ['clip-edits-1'],
      ...(useTracks ? { tracks: [{ id: 'v1', name: 'V1', type: 'video' }] } : {}),
      boxes: [
        { id: 'c1', ...(useTracks ? { track: 'v1', start: 0 } : {}), frames: 60, exact: true, trim_out: 40, prompt: 'A' },
        { id: 'c2', ...(useTracks ? { track: 'v1', start: 40 } : {}), cut: true, frames: 60, exact: true, trim_in: 10, trim_out: 50, prompt: 'B' },
      ],
      bridges: [
        { before: 'c2', mode: 'replace', total_frames: 20, left_frames: 10, prompt: 'Replace' },
      ],
    }));
    assert.deepEqual(model.findAdjacentNeighbors(replaceState, 1), { leftIndex: 0, rightIndex: null });
    assert.equal(model.slideSeam(replaceState, 0, 1, 3).delta, 3);
  }
});

test('0-frame, 1-frame, and zero-headroom boundary clips are guarded and clamped cleanly', () => {
  // 0-frame clip is rejected in slideSeam and slideClip
  const zeroState = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1', 'timeline-tracks-1'],
    tracks: [{ id: 'v1', name: 'V1', type: 'video' }],
    boxes: [
      { id: 'c1', track: 'v1', start: 0, frames: 40, exact: true, prompt: 'Zero' },
      { id: 'c2', track: 'v1', start: 0, frames: 40, exact: true, prompt: 'B' },
      { id: 'c3', track: 'v1', start: 40, frames: 40, exact: true, prompt: 'C' },
    ],
  }));
  // Force 0 rendered frames (renderedFrames returns 0 when box.frames is null)
  zeroState.boxes[0].frames = null;
  zeroState.boxes[1].start = 0;
  assert.equal(model.renderedFrames(zeroState, 0), 0);
  assert.throws(() => model.slideSeam(zeroState, 0, 1, 1), /at least 1 rendered frame/i);
  assert.throws(() => model.slideClip(zeroState, 1, 1), /at least 1 rendered frame/i);

  // 0-frame middle clip is rejected in slideClip
  const zeroMidState = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1', 'timeline-tracks-1'],
    tracks: [{ id: 'v1', name: 'V1', type: 'video' }],
    boxes: [
      { id: 'c1', track: 'v1', start: 0, frames: 40, exact: true, trim_out: 30, prompt: 'A' },
      { id: 'c2', track: 'v1', start: 30, frames: 40, exact: true, prompt: 'ZeroMid' },
      { id: 'c3', track: 'v1', start: 30, frames: 40, exact: true, trim_in: 10, prompt: 'C' },
    ],
  }));
  zeroMidState.boxes[1].frames = null;
  assert.equal(model.renderedFrames(zeroMidState, 1), 0);
  assert.throws(() => model.slideClip(zeroMidState, 1, 2), /at least 1 rendered frame/i);

  // 1-frame clip cannot be shrunk below 1f
  const oneFrameState = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1', 'timeline-tracks-1'],
    tracks: [{ id: 'v1', name: 'V1', type: 'video' }],
    boxes: [
      { id: 'c1', track: 'v1', start: 0, frames: 40, exact: true, trim_in: 10, trim_out: 11, prompt: 'OneF' },
      { id: 'c2', track: 'v1', start: 1, frames: 40, exact: true, trim_in: 10, trim_out: 30, prompt: 'B' },
    ],
  }));
  const rLeft = model.slideSeam(oneFrameState, 0, 1, -5);
  assert.equal(rLeft.delta, 0);
  assert.equal(model.visibleFrames(oneFrameState, 0), 1);
  assert.equal(oneFrameState.boxes[1].start, 1);

  // Zero-headroom clips clamp cleanly to delta 0
  const noHeadroom = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1', 'timeline-tracks-1'],
    tracks: [{ id: 'v1', name: 'V1', type: 'video' }],
    boxes: [
      { id: 'c1', track: 'v1', start: 0, frames: 40, exact: true, prompt: 'A' },
      { id: 'c2', track: 'v1', start: 40, frames: 40, exact: true, prompt: 'B' },
      { id: 'c3', track: 'v1', start: 80, frames: 40, exact: true, prompt: 'C' },
    ],
  }));
  assert.equal(model.slideSeam(noHeadroom, 0, 1, 10).delta, 0);
  assert.equal(model.slideSeam(noHeadroom, 0, 1, -10).delta, 0);
  assert.equal(model.slideClip(noHeadroom, 1, 10).delta, 0);
  assert.equal(model.slideClip(noHeadroom, 1, -10).delta, 0);
  assert.equal(noHeadroom.boxes[1].start, 40);
  assert.equal(noHeadroom.boxes[2].start, 80);
});

test('ExpandedTimeline read-only guard disables Trim Mode button, exits Trim Mode, and blocks activation', () => {
  const { et, editor } = makeMockExpandedTimeline({
    version: 1,
    requires: ['clip-edits-1', 'timeline-tracks-1'],
    tracks: [{ id: 'v1', name: 'V1', type: 'video' }],
    boxes: [
      { id: 'c1', track: 'v1', start: 0, frames: 60, exact: true, trim_out: 40, prompt: 'A' },
      { id: 'c2', track: 'v1', start: 40, frames: 60, exact: true, trim_in: 10, prompt: 'B' },
    ],
  });

  et.setTrimMode(true);
  assert.equal(et.isTrimMode(), true);
  assert.equal(et.trimModeBtn.disabled, false);

  // Enter read-only mode -> Trim Mode automatically exits and button disables
  editor.readOnly = ['Rendering in progress'];
  et.render();
  assert.equal(et.isTrimMode(), false);
  assert.equal(et.trimModeBtn.disabled, true);
  assert.equal(et.trimModeBtn.getAttribute('aria-pressed'), 'false');
  assert.equal(et.root.classList.contains('is-trim-mode'), false);

  // Attempting to activate Trim Mode while read-only stays false
  assert.equal(et.setTrimMode(true), false);
  assert.equal(et.toggleTrimMode(), false);
  assert.equal(et.isTrimMode(), false);

  // Exit read-only -> button re-enables and Trim Mode can be activated again
  editor.readOnly = [];
  et.render();
  assert.equal(et.trimModeBtn.disabled, false);
  assert.equal(et.toggleTrimMode(), true);
  assert.equal(et.isTrimMode(), true);
});

test('ExpandedTimeline click without drag in Trim Mode preserves pointer focus/selection and suppresses locked hover', () => {
  const { et, getState, getCommits } = makeMockExpandedTimeline({
    version: 1,
    requires: ['clip-edits-1', 'timeline-tracks-1'],
    tracks: [{ id: 'v1', name: 'V1', type: 'video' }],
    boxes: [
      { id: 'c1', track: 'v1', start: 0, frames: 60, exact: true, trim_out: 40, prompt: 'A' },
      { id: 'c2', track: 'v1', start: 40, frames: 60, exact: true, trim_in: 10, trim_out: 50, prompt: 'B' },
      { id: 'c3', track: 'v1', start: 80, frames: 60, exact: true, trim_in: 15, prompt: 'C' },
    ],
  });
  et.setTrimMode(true);

  const card = et._videoNodes.get('c2').card;
  card.getBoundingClientRect = () => ({ left: 100, top: 50, right: 300, bottom: 170, width: 200, height: 120 });

  for (const [label, coords] of [
    ['roll edge', { clientX: 104, clientY: 80 }],
    ['slip body', { clientX: 200, clientY: 75 }],
    ['slide body', { clientX: 200, clientY: 145 }],
  ]) {
    let prevented = false;
    let stopped = false;
    const downEvt = {
      ...makePointerEvent('pointerdown', { ...coords, target: card }),
      preventDefault() { prevented = true; },
      stopPropagation() { stopped = true; },
    };
    et._suppressClickUntil = 0;
    card.dispatchEvent(downEvt);
    globalThis.window.dispatchEvent(makePointerEvent('pointerup', coords));
    assert.equal(prevented, false, `${label}: pointerdown should not preventDefault before drag threshold`);
    assert.equal(stopped, false, `${label}: pointerdown should not stopPropagation before drag threshold`);
    assert.equal(et._suppressClickUntil, 0, `${label}: click without drag should not suppress click selection`);
  }
  assert.equal(getCommits(), 0);

  // Hover sets data-trim-hover on unlocked track, skips/clears on locked track
  card.dispatchEvent(makePointerEvent('pointermove', { clientX: 104, clientY: 80, target: card }));
  assert.equal(card.dataset.trimHover, 'roll');
  tracks.setTrackLocked(getState(), 'v1', true);
  card.dispatchEvent(makePointerEvent('pointermove', { clientX: 104, clientY: 80, target: card }));
  assert.equal(card.dataset.trimHover, undefined);
});

test('ExpandedTimeline Escape and pointercancel abort Slip, Roll, and Slide drags with DOM restored and 0 commits', () => {
  const { et, getState, getCommits } = makeMockExpandedTimeline({
    version: 1,
    requires: ['clip-edits-1', 'timeline-tracks-1'],
    tracks: [{ id: 'v1', name: 'V1', type: 'video' }],
    boxes: [
      { id: 'c1', track: 'v1', start: 0, frames: 60, exact: true, trim_in: 0, trim_out: 40, prompt: 'A' },
      { id: 'c2', track: 'v1', start: 40, frames: 60, exact: true, trim_in: 10, trim_out: 50, prompt: 'B' },
      { id: 'c3', track: 'v1', start: 80, frames: 60, exact: true, trim_in: 15, trim_out: 55, prompt: 'C' },
    ],
  });
  et.setTrimMode(true);

  const c1Node = et._videoNodes.get('c1');
  const c2Node = et._videoNodes.get('c2');
  const c3Node = et._videoNodes.get('c3');
  c2Node.card.getBoundingClientRect = () => ({ left: 100, top: 50, right: 300, bottom: 170, width: 200, height: 120 });

  const origC1W = c1Node.col.style.width;
  const origC2Left = c2Node.col.style.left;
  const origC3W = c3Node.col.style.width;
  const origC3Left = c3Node.col.style.left;
  const origC1Dur = c1Node.durEl.textContent;
  const origC3Dur = c3Node.durEl.textContent;

  const pxPerFrame = et._timelinePxPerFrame(200, 40);

  // 1) Slip aborted by Escape
  c2Node.card.dispatchEvent(makePointerEvent('pointerdown', { clientX: 200, clientY: 70, target: c2Node.card }));
  globalThis.window.dispatchEvent(makePointerEvent('pointermove', { clientX: 200 + Math.round(6 * pxPerFrame), clientY: 70 }));
  assert.equal(c2Node.card.classList.contains('is-trim-slipping'), true);
  globalThis.window.dispatchEvent({ type: 'keydown', key: 'Escape', preventDefault() {}, stopPropagation() {} });
  assert.equal(c2Node.card.classList.contains('is-trim-slipping'), false);
  assert.equal(getState().boxes[1].trim_in, 10);

  // 2) Roll aborted by pointercancel
  c2Node.card.dispatchEvent(makePointerEvent('pointerdown', { clientX: 104, clientY: 80, target: c2Node.card }));
  globalThis.window.dispatchEvent(makePointerEvent('pointermove', { clientX: 104 + Math.round(6 * pxPerFrame), clientY: 80 }));
  assert.equal(c2Node.card.classList.contains('is-trim-rolling'), true);
  globalThis.window.dispatchEvent(makePointerEvent('pointercancel', { clientX: 104 + Math.round(6 * pxPerFrame), clientY: 80 }));
  assert.equal(c2Node.card.classList.contains('is-trim-rolling'), false);
  assert.equal(c1Node.col.style.width, origC1W);
  assert.equal(c2Node.col.style.left, origC2Left);
  assert.equal(c1Node.durEl.textContent, origC1Dur);

  // 3) Slide aborted by Escape
  c2Node.card.dispatchEvent(makePointerEvent('pointerdown', { clientX: 200, clientY: 145, target: c2Node.card }));
  globalThis.window.dispatchEvent(makePointerEvent('pointermove', { clientX: 200 + Math.round(6 * pxPerFrame), clientY: 145 }));
  assert.equal(c2Node.card.classList.contains('is-trim-sliding'), true);
  globalThis.window.dispatchEvent({ type: 'keydown', key: 'Escape', preventDefault() {}, stopPropagation() {} });
  assert.equal(c2Node.card.classList.contains('is-trim-sliding'), false);
  assert.equal(c1Node.col.style.width, origC1W);
  assert.equal(c2Node.col.style.left, origC2Left);
  assert.equal(c3Node.col.style.width, origC3W);
  assert.equal(c3Node.col.style.left, origC3Left);
  assert.equal(c1Node.durEl.textContent, origC1Dur);
  assert.equal(c3Node.durEl.textContent, origC3Dur);

  assert.equal(getCommits(), 0);
  assert.equal(getState().boxes[0].trim_out, 40);
  assert.equal(getState().boxes[1].start, 40);
  assert.equal(getState().boxes[2].start, 80);
});

test('ExpandedTimeline uses timeline-wide pxPerFrame for clamped clips and suppresses snap guide/tag when clamped', () => {
  // 1) 1f clip clamped to 40px min-width should still use contentW / totalFrames
  const { et: clampedEt } = makeMockExpandedTimeline({
    version: 1,
    requires: ['clip-edits-1', 'timeline-tracks-1'],
    tracks: [{ id: 'v1', name: 'V1', type: 'video' }],
    boxes: [
      { id: 'c1', track: 'v1', start: 0, frames: 40, exact: true, trim_in: 0, trim_out: 1, prompt: 'OneF' },
      { id: 'c2', track: 'v1', start: 1, frames: 120, exact: true, prompt: 'Long' },
    ],
  });
  const expectedScale = Math.max(0.5, clampedEt._layout.contentW / clampedEt._spans.totalFrames);
  assert.equal(clampedEt._timelinePxPerFrame(40, 1), expectedScale);
  assert.ok(expectedScale < 40, '1f min-width-clamped clip does not inflate pxPerFrame to 40');

  // 2) Clamped Roll/Slide suppresses snap guide and snap tag when headroom stops short of playhead snap
  const { et, editor } = makeMockExpandedTimeline({
    version: 1,
    requires: ['clip-edits-1', 'timeline-tracks-1'],
    tracks: [{ id: 'v1', name: 'V1', type: 'video' }],
    boxes: [
      { id: 'c1', track: 'v1', start: 0, frames: 43, exact: true, trim_in: 0, trim_out: 40, prompt: 'A' },
      { id: 'c2', track: 'v1', start: 40, frames: 60, exact: true, trim_in: 10, trim_out: 50, prompt: 'B' },
      { id: 'c3', track: 'v1', start: 80, frames: 60, exact: true, trim_in: 10, trim_out: 50, prompt: 'C' },
    ],
  });
  // c1 only has +3f tail headroom (40 -> 43), while playhead sits at frame 45
  editor.playheadFrame = 45;
  et.setTrimMode(true);
  const c2Card = et._videoNodes.get('c2').card;
  c2Card.getBoundingClientRect = () => ({ left: 100, top: 50, right: 300, bottom: 170, width: 200, height: 120 });
  const pxPerFrame = et._timelinePxPerFrame(200, 40);

  // Roll right toward frame 45 -> snaps to 45 (+5f) but clamps to +3f
  c2Card.dispatchEvent(makePointerEvent('pointerdown', { clientX: 104, clientY: 80, target: c2Card }));
  globalThis.window.dispatchEvent(makePointerEvent('pointermove', { clientX: 104 + Math.round(5 * pxPerFrame), clientY: 80 }));
  const rollReadout = et.canvasEl.childNodes.find((n) => n.classList?.contains?.('h3cet-drag-readout'));
  const rollGuide = et.canvasEl.childNodes.find((n) => n.classList?.contains?.('h3cet-snap-guide'));
  assert.match(rollReadout.textContent, /^Roll \+3f · L\[0, 43\) R\[13, 50\)$/);
  assert.equal(rollReadout.textContent.includes('playhead'), false);
  assert.equal(rollGuide.hidden, true);
  globalThis.window.dispatchEvent({ type: 'keydown', key: 'Escape', preventDefault() {}, stopPropagation() {} });

  // Slide right toward frame 45 -> snaps to 45 (+5f) but clamps to +3f
  c2Card.dispatchEvent(makePointerEvent('pointerdown', { clientX: 200, clientY: 145, target: c2Card }));
  globalThis.window.dispatchEvent(makePointerEvent('pointermove', { clientX: 200 + Math.round(5 * pxPerFrame), clientY: 145 }));
  const slideReadout = et.canvasEl.childNodes.find((n) => n.classList?.contains?.('h3cet-drag-readout'));
  const slideGuide = et.canvasEl.childNodes.find((n) => n.classList?.contains?.('h3cet-snap-guide'));
  assert.match(slideReadout.textContent, /^Slide \+3f · L\[0, 43\) R\[13, 50\)$/);
  assert.equal(slideReadout.textContent.includes('playhead'), false);
  assert.equal(slideGuide.hidden, true);
  globalThis.window.dispatchEvent({ type: 'keydown', key: 'Escape', preventDefault() {}, stopPropagation() {} });
});

