import test from 'node:test';
import assert from 'node:assert/strict';
import { findAll, installDom } from './fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import { TimelineEditor } from '../../web/h3c_timeline_editor.mjs';
import { ExpandedTimeline } from '../../web/h3c_expanded_timeline.mjs';
import {
  attachAccessibleSlider,
  closeHandleStepper,
  formatFrameTime,
  formatTimecode,
  getActiveHandleStepper,
} from '../../web/h3c_accessible_handle.mjs';

function setupDom() {
  installDom();
  const body = document.createElement('body');
  const docEl = document.createElement('html');
  document.body = body;
  document.documentElement = docEl;
  const origGetById = document.getElementById;
  const findById = (node, id) => {
    if (!node) return null;
    if (node.id === id) return node;
    for (const child of node.children ?? []) {
      const hit = findById(child, id);
      if (hit) return hit;
    }
    return null;
  };
  document.getElementById = (id) => origGetById(id) || findById(body, id);
  const proto = Object.getPrototypeOf(document.createElement('div'));
  proto.focus = function focus() {
    document.activeElement = this;
    this.dispatchEvent({ type: 'focus', target: this, bubbles: false, preventDefault() {}, stopPropagation() {} });
  };
  proto.blur = function blur() {
    if (document.activeElement === this) document.activeElement = null;
    this.dispatchEvent({ type: 'blur', target: this, relatedTarget: null, bubbles: false, preventDefault() {}, stopPropagation() {} });
  };
  proto.getBoundingClientRect = () => ({ left: 100, top: 100, right: 500, bottom: 140, width: 400, height: 40 });
  proto.setCustomValidity ??= () => {};
  proto.checkValidity ??= () => true;
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
  proto.matches = function matches(selector) {
    const tag = this.tagName?.toLowerCase() ?? '';
    return String(selector).split(',').some((raw) => {
      let rest = raw.trim();
      if (!rest) return false;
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
      if (classes.some((c) => !this.classList.contains(c))) return false;
      for (const [name, expected] of attrs) {
        const actual = this.getAttribute(name);
        if (expected === null ? actual === null : actual !== expected) return false;
      }
      return true;
    });
  };
  proto.querySelectorAll = function querySelectorAll(selector) {
    return findAll(this, (node) => node !== this && node.matches?.(selector));
  };
  proto.querySelector = function querySelector(selector) {
    return this.querySelectorAll(selector)[0] ?? null;
  };
  proto.closest = function closest(selector) {
    for (let cur = this; cur; cur = cur.parentNode) {
      if (cur.matches?.(selector)) return cur;
    }
    return null;
  };
  proto.click = function click() {
    if (!this.disabled) {
      this.dispatchEvent({ type: 'click', target: this, bubbles: true, button: 0, preventDefault() {}, stopPropagation() {} });
    }
  };
  closeHandleStepper();
}

function keydown(target, key, opts = {}) {
  let prevented = false;
  let stopped = false;
  const event = {
    type: 'keydown',
    target,
    key,
    shiftKey: Boolean(opts.shiftKey),
    ctrlKey: Boolean(opts.ctrlKey),
    metaKey: Boolean(opts.metaKey),
    bubbles: true,
    defaultPrevented: false,
    preventDefault() { prevented = true; event.defaultPrevented = true; },
    stopPropagation() { stopped = true; },
  };
  target.dispatchEvent(event);
  return { prevented, stopped };
}

function makeEditor(initialState, { statusBoxes = null, tracksEnabled = false } = {}) {
  let raw = JSON.stringify(initialState);
  let undoCount = 0;
  const host = {
    read: () => raw,
    write: (next) => { raw = next; },
    changed: () => {},
    context: () => 39,
    connected: () => ({ images: [], audios: [], videos: [] }),
    readOnly: () => [],
    undoStep: () => { undoCount += 1; },
    status: async () => ({
      boxes: statusBoxes ?? initialState.boxes.map((b) => ({ id: b.id, status: 'pending' })),
    }),
    getUndoCount: () => undoCount,
  };
  const editor = new TimelineEditor(host);
  if (statusBoxes) {
    editor.status = { boxes: statusBoxes };
    editor.statusById = new Map(statusBoxes.map((b) => [b.id, b]));
  }
  if (tracksEnabled && editor.trackEditor) {
    editor.trackEditor.expanded = true;
  }
  editor.renderTrack();
  document.body.append(editor.root);
  return { editor, host, readState: () => JSON.parse(raw) };
}

function assertSliderAria(handle, name) {
  assert.equal(handle.getAttribute('role'), 'slider', `${name}: role="slider"`);
  assert.equal(handle.getAttribute('tabindex'), '0', `${name}: tabindex="0"`);
  assert.equal(handle.getAttribute('aria-orientation'), 'horizontal', `${name}: aria-orientation="horizontal"`);
  assert.ok(handle.getAttribute('aria-label'), `${name}: aria-label present`);
  assert.notEqual(handle.getAttribute('aria-valuemin'), null, `${name}: aria-valuemin present`);
  assert.notEqual(handle.getAttribute('aria-valuemax'), null, `${name}: aria-valuemax present`);
  assert.notEqual(handle.getAttribute('aria-valuenow'), null, `${name}: aria-valuenow present`);
  assert.ok(handle.getAttribute('aria-valuetext'), `${name}: aria-valuetext present`);
  assert.ok(handle.dataset.handleKey, `${name}: data-handle-key present`);
}

test('shared accessible slider helper supports keyboard nudging, Shift slide, bounds, and inline stepper', () => {
  setupDom();
  let val = 20;
  let slideDelta = 0;
  const el = document.createElement('div');
  document.body.append(el);
  attachAccessibleSlider(el, {
    handleKey: 'unit-test-handle',
    label: 'Test seam',
    hintKind: 'seam',
    getMin: () => 0,
    getMax: () => 100,
    getValue: () => val,
    step: 1,
    coarseStep: 10,
    formatValue: (v) => formatFrameTime(v, 24),
    onChange: (next) => { val = next; },
    onShiftStep: (d) => { slideDelta += d; },
  });

  assertSliderAria(el, 'unit handle');
  assert.equal(el.getAttribute('aria-describedby'), 'h3c-handle-hint-seam');
  assert.ok(document.getElementById('h3c-handle-hint-seam')?.textContent.includes('Shift'));

  const k1 = keydown(el, 'ArrowRight');
  assert.equal(k1.prevented, true);
  assert.equal(val, 21);
  assert.equal(el.getAttribute('aria-valuenow'), '21');

  keydown(el, 'ArrowLeft');
  assert.equal(val, 20);

  keydown(el, 'PageUp');
  assert.equal(val, 30);

  keydown(el, 'PageDown');
  assert.equal(val, 20);

  keydown(el, 'Home');
  assert.equal(val, 0);

  keydown(el, 'End');
  assert.equal(val, 100);

  keydown(el, 'ArrowRight', { shiftKey: true });
  assert.equal(slideDelta, 1);

  // Single-pointer click opens inline stepper popover with <button type="button"> controls
  el.click();
  const stepper = getActiveHandleStepper();
  assert.ok(stepper, 'stepper popover opens on click');
  const decBtn = findAll(stepper, (n) => n.tagName === 'BUTTON' && n.dataset.step === 'dec')[0];
  const slideIncBtn = findAll(stepper, (n) => n.tagName === 'BUTTON' && n.dataset.step === 'slide-inc')[0];
  assert.ok(decBtn, 'decrement stepper button present');
  assert.ok(slideIncBtn, 'slide increment stepper button present');
  decBtn.click();
  assert.equal(val, 99);
  slideIncBtn.click();
  assert.equal(slideDelta, 2);

  keydown(el, 'Escape');
  assert.equal(getActiveHandleStepper(), null, 'Escape closes stepper popover');
  assert.equal(formatTimecode(36, 192, 24), '00:01:12 (frame 36 of 192)');
});

test('Classic Timeline: trim, resize, seam slide, patch fade, and playhead handles work via keyboard and single-pointer steppers with focus preserved', () => {
  setupDom();
  const state = {
    version: 1,
    prompt: 'Test',
    boxes: [
      {
        id: 'c1', frames: 48, exact: true, prompt: 'Clip 1', seed: 1, cut: true,
        patches: [{ id: 'p1', kind: 'ai_chunk', in_frame: 0, out_frame: 48, fade_in: 2, fade_out: 3 }],
      },
      { id: 'c2', frames: 48, exact: true, prompt: 'Clip 2', seed: 2, cut: true },
      { id: 'c3', frames: 73, exact: false, prompt: 'Clip 3', seed: 3, cut: true },
    ],
  };
  const statusBoxes = [
    { id: 'c1', status: 'done', video: { file: 'c1.mp4', frames: 48 } },
    { id: 'c2', status: 'done', video: { file: 'c2.mp4', frames: 48 } },
    { id: 'c3', status: 'pending' },
  ];
  const { editor, host } = makeEditor(state, { statusBoxes });

  // 1. Classic rendered clip trim In / Out
  const leftHandles = findAll(editor.trackEl, (n) => n.classList?.contains('h3ct-handle') && n.classList?.contains('left'));
  const rightHandles = findAll(editor.trackEl, (n) => n.classList?.contains('h3ct-handle') && n.classList?.contains('right'));
  assert.equal(leftHandles.length, 2);
  assert.equal(rightHandles.length, 2);
  assertSliderAria(leftHandles[0], 'classic trim In');
  assertSliderAria(rightHandles[0], 'classic trim Out');
  assert.equal(leftHandles[0].getAttribute('aria-describedby'), 'h3c-handle-hint-trim');

  leftHandles[0].focus();
  const undoBeforeTrim = host.getUndoCount();
  keydown(leftHandles[0], 'ArrowRight');
  assert.equal(editor.state.boxes[0].trim_in, 1);
  assert.ok(host.getUndoCount() > undoBeforeTrim, 'undoStep recorded on trim');
  assert.equal(document.activeElement, leftHandles[0], 'focus preserved on same DOM node after replaceChanged');
  assert.equal(leftHandles[0].getAttribute('aria-valuenow'), '1');

  // Trim Out via single-pointer stepper button
  rightHandles[0].click();
  const trimStepper = getActiveHandleStepper();
  assert.ok(trimStepper);
  const decOut = findAll(trimStepper, (n) => n.tagName === 'BUTTON' && n.dataset.step === 'dec')[0];
  decOut.click();
  assert.equal(editor.state.boxes[0].trim_out, 47);

  // 2. Classic seam handle: Arrow trims, Shift+Arrow slides shared seam
  const seams = findAll(editor.trackEl, (n) => n.classList?.contains('h3ct-seam-handle'));
  assert.equal(seams.length, 1);
  assertSliderAria(seams[0], 'classic seam');
  assert.equal(seams[0].getAttribute('aria-describedby'), 'h3c-handle-hint-seam');
  seams[0].focus();
  keydown(seams[0], 'ArrowRight', { shiftKey: true });
  assert.equal(editor.state.boxes[0].trim_out, undefined, 'left clip trim_out returned to full 48');
  assert.equal(editor.state.boxes[1].trim_in, 1, 'right clip trim_in slid to 1');
  assert.equal(document.activeElement, seams[0], 'focus stays on seam handle across slide');

  // 3. Classic unrendered clip resize handle (H3 grid = 17f)
  const resizeHandles = findAll(editor.trackEl, (n) => n.classList?.contains('h3ct-handle') && !n.classList?.contains('left') && !n.classList?.contains('right'));
  assert.equal(resizeHandles.length, 1);
  assertSliderAria(resizeHandles[0], 'classic resize');
  resizeHandles[0].focus();
  const framesBefore = editor.state.boxes[2].frames;
  keydown(resizeHandles[0], 'ArrowRight');
  assert.equal(editor.state.boxes[2].frames, framesBefore + model.GRID);
  assert.equal(document.activeElement, resizeHandles[0], 'focus stays on resize handle');

  // 4. Patch fade handles
  editor.select(0);
  editor.renderTrack();
  const fadeHandles = findAll(editor.stackEl, (n) => n.classList?.contains('h3ct-fade-handle'));
  assert.equal(fadeHandles.length, 2);
  assertSliderAria(fadeHandles[0], 'patch fade in');
  assertSliderAria(fadeHandles[1], 'patch fade out');
  fadeHandles[0].focus();
  keydown(fadeHandles[0], 'ArrowRight');
  assert.equal(editor.state.boxes[0].patches[0].fade_in, 3);
  assert.equal(document.activeElement?.dataset?.handleKey, fadeHandles[0].dataset.handleKey);

  // 5. Playhead slider (no aria-hidden on overlay/playhead, dispatches h3c-seek)
  assert.equal(editor.playheadOverlay.getAttribute('aria-hidden'), null);
  assert.equal(editor.playheadEl.getAttribute('aria-hidden'), null);
  editor.setPlayhead(10);
  assertSliderAria(editor.playheadHandleEl, 'playhead handle');
  assert.equal(editor.playheadHandleEl.getAttribute('aria-valuenow'), '10');
  assert.ok(editor.playheadHandleEl.getAttribute('aria-valuetext').includes('frame 10'));
  const sought = [];
  editor.rulerEl.addEventListener('h3c-seek', (e) => sought.push(e.detail.frame));
  keydown(editor.playheadHandleEl, 'ArrowRight');
  assert.equal(editor.playheadFrame, 11);
  assert.equal(sought.at(-1), 11);
  keydown(editor.playheadHandleEl, 'Home');
  assert.equal(editor.playheadFrame, 0);
  assert.equal(sought.at(-1), 0);
  keydown(editor.playheadHandleEl, 'End');
  assert.ok(editor.playheadFrame > 0);
});

test('Track Editor: seam and clip handles expose slider semantics, keyboard trim/slide/resize, and focus preservation', () => {
  setupDom();
  const state = {
    version: 1,
    prompt: 'Tracks',
    tracks: [{ id: 'v1', type: 'video', name: 'V1' }],
    boxes: [
      { id: 't1', track: 'v1', start: 0, frames: 48, exact: true, prompt: 'A', seed: 1, cut: true },
      { id: 't2', track: 'v1', start: 48, frames: 48, exact: true, prompt: 'B', seed: 2, cut: true },
      { id: 't3', track: 'v1', start: 120, frames: 56, exact: false, prompt: 'C', seed: 3, cut: true },
    ],
  };
  const statusBoxes = [
    { id: 't1', status: 'done', video: { file: 't1.mp4', frames: 48 } },
    { id: 't2', status: 'done', video: { file: 't2.mp4', frames: 48 } },
    { id: 't3', status: 'pending' },
  ];
  const { editor } = makeEditor(state, { statusBoxes, tracksEnabled: true });

  const seamHandles = findAll(editor.trackEditor.rows, (n) => n.classList?.contains('h3ct-seam-handle'));
  assert.equal(seamHandles.length, 1);
  assertSliderAria(seamHandles[0], 'track editor seam');
  assert.equal(seamHandles[0].getAttribute('aria-describedby'), 'h3c-handle-hint-seam');

  // Trim left clip via seam ArrowLeft
  seamHandles[0].focus();
  keydown(seamHandles[0], 'ArrowLeft');
  assert.equal(editor.state.boxes[0].trim_out, 47);

  // Slide seam via Track Editor handle
  const rightHandles = findAll(editor.trackEditor.rows, (n) => n.classList?.contains('h3ct-handle') && n.classList?.contains('right'));
  assert.ok(rightHandles.length >= 2);
  assertSliderAria(rightHandles[0], 'track editor trim Out');
  rightHandles[0].focus();
  keydown(rightHandles[0], 'ArrowRight');
  assert.equal(editor.state.boxes[0].trim_out, undefined);
  assert.equal(document.activeElement?.dataset?.handleKey, rightHandles[0].dataset.handleKey);

  // Resize unrendered clip in Track Editor
  const resizeHandle = findAll(editor.trackEditor.rows, (n) => n.classList?.contains('h3ct-handle') && !n.classList?.contains('left') && !n.classList?.contains('right'))[0];
  assert.ok(resizeHandle);
  assertSliderAria(resizeHandle, 'track editor resize');
  const prevFrames = editor.state.boxes[2].frames;
  keydown(resizeHandle, 'ArrowRight');
  assert.equal(editor.state.boxes[2].frames, prevFrames + model.GRID);
});

test('Expanded Timeline: edge trim and H3-grid resize handles work via keyboard and single-pointer steppers with focus preserved', () => {
  setupDom();
  const state = {
    version: 1,
    prompt: 'Expanded',
    boxes: [
      { id: 'e1', frames: 48, exact: true, prompt: 'Rendered', seed: 1, cut: true },
      { id: 'e2', frames: 56, exact: false, prompt: 'Unrendered', seed: 2, cut: true },
    ],
  };
  const statusBoxes = [
    { id: 'e1', status: 'done', video: { file: 'e1.mp4', frames: 48 } },
    { id: 'e2', status: 'pending' },
  ];
  const { editor } = makeEditor(state, { statusBoxes });
  const expanded = new ExpandedTimeline(editor);
  expanded.active = true;
  document.body.append(expanded.root);
  expanded.render();

  const leftTrim = findAll(expanded.videoGrid, (n) => n.classList?.contains('h3cet-edge-handle') && n.dataset.trimEdge === 'left')[0];
  const rightTrim = findAll(expanded.videoGrid, (n) => n.classList?.contains('h3cet-edge-handle') && n.dataset.trimEdge === 'right')[0];
  const resizeH = findAll(expanded.videoGrid, (n) => n.classList?.contains('h3cet-edge-handle') && n.dataset.resizeEdge === 'right')[0];
  assert.ok(leftTrim && rightTrim && resizeH, 'all expanded edge handles rendered');
  assertSliderAria(leftTrim, 'expanded trim In');
  assertSliderAria(rightTrim, 'expanded trim Out');
  assertSliderAria(resizeH, 'expanded resize');

  leftTrim.focus();
  keydown(leftTrim, 'ArrowRight');
  expanded.render();
  assert.equal(editor.state.boxes[0].trim_in, 1);
  assert.equal(document.activeElement?.dataset?.handleKey, leftTrim.dataset.handleKey, 'focus restored after videoGrid rebuild');

  // Single-pointer stepper on resize handle
  const beforeResize = editor.state.boxes[1].frames;
  resizeH.click();
  const stepper = getActiveHandleStepper();
  assert.ok(stepper);
  const incBtn = findAll(stepper, (n) => n.tagName === 'BUTTON' && n.dataset.step === 'inc')[0];
  incBtn.click();
  assert.equal(editor.state.boxes[1].frames, beforeResize + model.GRID);
});

test('Audio Lanes: left and right trim handles call model.editAudioClip via keyboard and single-pointer steppers with focus preserved', () => {
  setupDom();
  const state = {
    version: 1,
    prompt: 'Audio',
    boxes: [{ id: 'a1', frames: 96, exact: true, prompt: 'Clip', seed: 1, cut: true }],
    audio_clips: [
      { slot: 'audio1', title: 'Music', start: 1.0, duration: 2.0, source_start: 0.5, source_duration: 5.0 },
    ],
  };
  const { editor, host } = makeEditor(state);

  const leftH = findAll(editor.audioLanes.lanes, (n) => n.classList?.contains('h3ct-audio-handle') && n.classList?.contains('left'))[0];
  const rightH = findAll(editor.audioLanes.lanes, (n) => n.classList?.contains('h3ct-audio-handle') && n.classList?.contains('right'))[0];
  assert.ok(leftH && rightH, 'audio trim handles rendered');
  assertSliderAria(leftH, 'audio trim left');
  assertSliderAria(rightH, 'audio trim right');

  leftH.focus();
  const undoBefore = host.getUndoCount();
  keydown(leftH, 'ArrowRight');
  assert.ok(Math.abs(editor.state.audio_clips[0].start - (1.0 + 1 / model.FPS)) < 1e-6);
  assert.ok(Math.abs(editor.state.audio_clips[0].duration - (2.0 - 1 / model.FPS)) < 1e-6);
  assert.ok(host.getUndoCount() > undoBefore, 'undoStep recorded on audio trim');
  assert.equal(document.activeElement?.dataset?.handleKey, leftH.dataset.handleKey, 'focus preserved across audio lane redraw');

  // Single-pointer stepper on right edge
  const durBefore = editor.state.audio_clips[0].duration;
  rightH.click();
  const stepper = getActiveHandleStepper();
  assert.ok(stepper);
  const incBtn = findAll(stepper, (n) => n.tagName === 'BUTTON' && n.dataset.step === 'inc')[0];
  incBtn.click();
  assert.ok(Math.abs(editor.state.audio_clips[0].duration - (durBefore + 1 / model.FPS)) < 1e-6);
});
