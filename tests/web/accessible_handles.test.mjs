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
  proto.pause ??= () => {};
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
    viewUrl: (f) => `/view/${f?.filename ?? ''}`,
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

test('shared accessible slider helper supports vertical orientation and preserves it across keyboard and stepper updates', () => {
  setupDom();
  let gain = 0;
  const verticalEl = document.createElement('div');
  document.body.append(verticalEl);
  attachAccessibleSlider(verticalEl, {
    handleKey: 'unit-vertical-gain',
    label: 'Audio gain',
    orientation: 'vertical',
    hintKind: 'audioGain',
    getMin: () => -36,
    getMax: () => 12,
    getValue: () => gain,
    step: 1,
    coarseStep: 6,
    formatValue: (v) => `${v >= 0 ? '+' : ''}${v} dB`,
    onStep: (delta) => { gain = Math.max(-36, Math.min(12, gain + delta)); },
  });

  assert.equal(verticalEl.getAttribute('role'), 'slider');
  assert.equal(verticalEl.getAttribute('aria-orientation'), 'vertical');

  keydown(verticalEl, 'ArrowUp');
  assert.equal(gain, 1);
  assert.equal(verticalEl.getAttribute('aria-orientation'), 'vertical');

  keydown(verticalEl, 'ArrowDown');
  assert.equal(gain, 0);
  assert.equal(verticalEl.getAttribute('aria-orientation'), 'vertical');

  verticalEl.click();
  const stepper = getActiveHandleStepper();
  assert.ok(stepper, 'stepper popover opens on vertical slider click');
  const incBtn = findAll(stepper, (n) => n.tagName === 'BUTTON' && n.dataset.step === 'inc')[0];
  incBtn.click();
  assert.equal(gain, 1);
  assert.equal(verticalEl.getAttribute('aria-orientation'), 'vertical');
  closeHandleStepper();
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

test('Expanded Timeline: repeated ArrowRight nudges on audio clip retain focus across lane rebuilds', () => {
  setupDom();
  const state = {
    version: 1,
    prompt: 'Audio nudge expanded',
    boxes: [{ id: 'v1', frames: 120, exact: true, prompt: 'Clip', seed: 1, cut: true }],
    audio_clips: [
      { slot: 'audio1', title: 'Music', start: 1.0, duration: 2.0, source_start: 0.5, source_duration: 5.0 },
    ],
  };
  const { editor } = makeEditor(state);
  const expanded = new ExpandedTimeline(editor);
  editor.expandedTimeline = expanded;
  expanded.active = true;
  document.body.append(expanded.root);
  expanded.render();

  const initialBar = findAll(expanded.audioTrack, (n) => n.classList?.contains('h3cet-audio-clip'))[0];
  assert.ok(initialBar, 'expanded audio clip bar should be rendered');
  assert.equal(initialBar.getAttribute('role'), 'group', 'audio clip bar should be a non-interactive group container');
  assert.equal(initialBar.getAttribute('tabindex'), null, 'audio clip bar should not be focusable');
  const initialSelect = findAll(initialBar, (n) => n.classList?.contains('h3cet-audio-select'))[0];
  assert.ok(initialSelect && initialSelect.tagName === 'BUTTON', 'audio clip bar should have sibling select button');
  assert.ok(initialSelect.dataset.handleKey, 'audio clip select button should expose data-handle-key');
  const expectedKey = initialSelect.dataset.handleKey;

  initialSelect.focus();
  assert.equal(document.activeElement, initialSelect);

  for (let i = 1; i <= 3; i += 1) {
    const active = document.activeElement;
    assert.equal(active?.dataset?.handleKey, expectedKey, `focus retained before nudge ${i}`);
    const res = keydown(active, 'ArrowRight');
    assert.equal(res.prevented, true);
    assert.equal(res.stopped, true);
    assert.equal(document.activeElement?.dataset?.handleKey, expectedKey, `focus retained after nudge ${i}`);
    assert.equal(document.activeElement?.dataset?.audioSlot, 'audio1');
  }

  assert.ok(Math.abs(editor.state.audio_clips[0].start - (1.0 + 3 / model.FPS)) < 1e-6);
});

test('Compact Timeline (AudioLanes): repeated Alt+ArrowRight nudges retain focus across lane rebuilds', () => {
  setupDom();
  const state = {
    version: 1,
    prompt: 'Audio nudge compact',
    boxes: [{ id: 'v1', frames: 120, exact: true, prompt: 'Clip', seed: 1, cut: true }],
    audio_clips: [
      { slot: 'audio1', title: 'Music', start: 1.0, duration: 2.0, source_start: 0.5, source_duration: 5.0 },
    ],
  };
  const { editor } = makeEditor(state);

  const initialBar = findAll(editor.audioLanes.lanes, (n) => n.classList?.contains('h3ct-audio-clip'))[0];
  assert.ok(initialBar, 'compact audio clip bar should be rendered');
  assert.equal(initialBar.getAttribute('role'), 'group');
  const initialSelect = findAll(initialBar, (n) => n.classList?.contains('h3ct-audio-select'))[0];
  assert.ok(initialSelect && initialSelect.tagName === 'BUTTON', 'compact audio clip should expose sibling select button');
  assert.ok(initialSelect.dataset.handleKey, 'compact audio clip select button should expose data-handle-key');
  const expectedKey = initialSelect.dataset.handleKey;

  initialSelect.focus();
  assert.equal(document.activeElement, initialSelect);

  for (let i = 1; i <= 3; i += 1) {
    const active = document.activeElement;
    assert.equal(active?.dataset?.handleKey, expectedKey, `focus retained before compact nudge ${i}`);
    let prevented = false;
    let stopped = false;
    active.dispatchEvent({
      type: 'keydown',
      target: active,
      key: 'ArrowRight',
      altKey: true,
      ctrlKey: false,
      metaKey: false,
      shiftKey: false,
      bubbles: true,
      defaultPrevented: false,
      preventDefault() { prevented = true; this.defaultPrevented = true; },
      stopPropagation() { stopped = true; },
    });
    assert.equal(prevented, true);
    assert.equal(stopped, true);
    assert.equal(document.activeElement?.dataset?.handleKey, expectedKey, `focus retained after compact nudge ${i}`);
  }

  assert.ok(Math.abs(editor.state.audio_clips[0].start - (1.0 + 3 / model.FPS)) < 1e-6);
});

test('Expanded Timeline: audio trim handles expose accessible sliders, retain focus on Arrow/Shift+Arrow, guard parent bar, and include focus-visible CSS', () => {
  setupDom();
  const state = {
    version: 1,
    prompt: 'Expanded audio trim',
    boxes: [{ id: 'v1', frames: 120, exact: true, prompt: 'Clip', seed: 1, cut: true }],
    audio_clips: [
      { slot: 'audio1', title: 'Music', start: 1.0, duration: 2.0, source_start: 0.5, source_duration: 5.0 },
    ],
  };
  const { editor, host } = makeEditor(state);
  const expanded = new ExpandedTimeline(editor);
  editor.expandedTimeline = expanded;
  expanded.active = true;
  document.body.append(expanded.root);
  expanded.render();

  const bar = findAll(expanded.audioTrack, (n) => n.classList?.contains('h3cet-audio-clip'))[0];
  const leftH = findAll(expanded.audioTrack, (n) => n.classList?.contains('h3cet-audio-handle') && n.classList?.contains('left'))[0];
  const rightH = findAll(expanded.audioTrack, (n) => n.classList?.contains('h3cet-audio-handle') && n.classList?.contains('right'))[0];
  assert.ok(bar && leftH && rightH, 'expanded audio clip and trim handles rendered');

  assertSliderAria(leftH, 'expanded audio trim left');
  assertSliderAria(rightH, 'expanded audio trim right');
  assert.equal(leftH.getAttribute('aria-describedby'), 'h3c-handle-hint-audio');
  assert.equal(rightH.getAttribute('aria-describedby'), 'h3c-handle-hint-audio');

  // Verify focus-visible CSS rules are injected in both stylesheets
  const handleCss = document.getElementById('h3c-accessible-handle-style')?.textContent ?? '';
  assert.match(handleCss, /\.h3cet-audio-handle:focus-visible/);
  assert.match(handleCss, /\.h3cet-audio-handle:focus-visible::after/);
  const expandedCss = document.getElementById('h3cet-style')?.textContent ?? '';
  assert.match(expandedCss, /\.h3cet-audio-handle:focus-visible::after/);
  assert.match(expandedCss, /\.h3cet-audio-handle:focus-visible/);

  // Fine 1-frame left trim via ArrowRight retains focus
  leftH.focus();
  const undoBefore = host.getUndoCount();
  keydown(leftH, 'ArrowRight');
  assert.ok(Math.abs(editor.state.audio_clips[0].start - (1.0 + 1 / model.FPS)) < 1e-6);
  assert.ok(Math.abs(editor.state.audio_clips[0].duration - (2.0 - 1 / model.FPS)) < 1e-6);
  assert.ok(host.getUndoCount() > undoBefore, 'undoStep recorded on expanded audio trim');
  assert.equal(document.activeElement?.dataset?.handleKey, leftH.dataset.handleKey, 'focus preserved on left handle');

  // Coarse 10-frame right trim via Shift+ArrowRight retains focus
  const rebuiltRight = findAll(expanded.audioTrack, (n) => n.classList?.contains('h3cet-audio-handle') && n.classList?.contains('right'))[0];
  const durBeforeCoarse = editor.state.audio_clips[0].duration;
  rebuiltRight.focus();
  keydown(rebuiltRight, 'ArrowRight', { shiftKey: true });
  assert.ok(Math.abs(editor.state.audio_clips[0].duration - (durBeforeCoarse + 10 / model.FPS)) < 1e-6);
  assert.equal(document.activeElement?.dataset?.handleKey, rebuiltRight.dataset.handleKey, 'focus preserved on right handle');

  // Guard: keydown events originating on child role="slider" trim handle do NOT trigger parent bar nudge or popover
  const rebuiltBar = findAll(expanded.audioTrack, (n) => n.classList?.contains('h3cet-audio-clip'))[0];
  const childSlider = findAll(rebuiltBar, (n) => n.classList?.contains('h3cet-audio-handle'))[0];
  const startBeforeChildEnter = editor.state.audio_clips[0].start;
  let popoverOpened = false;
  expanded._openAudioPopover = () => { popoverOpened = true; };
  rebuiltBar.dispatchEvent({
    type: 'keydown',
    target: childSlider,
    key: 'Enter',
    bubbles: true,
    defaultPrevented: false,
    preventDefault() {},
    stopPropagation() {},
  });
  rebuiltBar.dispatchEvent({
    type: 'keydown',
    target: childSlider,
    key: 'ArrowRight',
    bubbles: true,
    defaultPrevented: false,
    preventDefault() {},
    stopPropagation() {},
  });
  assert.equal(popoverOpened, false, 'child slider Enter must not open parent audio popover');
  assert.equal(editor.state.audio_clips[0].start, startBeforeChildEnter, 'child slider ArrowRight must not nudge parent clip');
});

test('Expanded and Compact timelines: Delete/Backspace on focused audio clip removes only that audio clip, records undo, updates refs, and moves focus cleanly', () => {
  setupDom();
  const state = {
    version: 1,
    prompt: 'Delete audio',
    boxes: [
      { id: 'v1', frames: 96, exact: true, prompt: 'Clip 1', seed: 1, cut: true },
      { id: 'v2', frames: 96, exact: true, prompt: 'Clip 2', seed: 2, cut: true },
    ],
    audio_clips: [
      { slot: 'audio1', file: { filename: 'a1.wav' }, title: 'Track 1', start: 0, duration: 2, source_start: 0, source_duration: 4 },
      { slot: 'audio2', file: { filename: 'a2.wav' }, title: 'Track 2', start: 1, duration: 2, source_start: 0, source_duration: 4 },
    ],
    reference_replacements: {
      audio1: { filename: 'rep1.wav' },
      audio2: { filename: 'rep2.wav' },
    },
  };
  const { editor, host } = makeEditor(state);
  const expanded = new ExpandedTimeline(editor);
  editor.expandedTimeline = expanded;
  expanded.active = true;
  document.body.append(expanded.root);
  expanded.render();

  const bars = findAll(expanded.audioTrack, (n) => n.classList?.contains('h3cet-audio-clip'));
  const selects = findAll(expanded.audioTrack, (n) => n.classList?.contains('h3cet-audio-select'));
  assert.equal(bars.length, 2);
  assert.equal(selects.length, 2);
  selects[0].focus();

  const undoBefore = host.getUndoCount();
  const del1 = keydown(selects[0], 'Delete');
  assert.equal(del1.prevented, true, 'Delete prevented on expanded audio select button');
  assert.equal(del1.stopped, true, 'Delete propagation stopped so Studio.key() never deletes video clip');
  assert.equal(editor.state.boxes.length, 2, 'video boxes remain untouched');
  assert.deepEqual(editor.state.audio_clips.map((c) => c.slot), ['audio2']);
  assert.ok(editor.state.disabled_refs.includes('audio1'), 'disabled_refs updated for deleted file-backed audio');
  assert.equal(editor.state.reference_replacements?.audio1, undefined, 'reference_replacements entry cleaned up');
  assert.ok(editor.state.reference_replacements?.audio2, 'other reference_replacements preserved');
  assert.ok(host.getUndoCount() >= undoBefore + 2, 'undoStep recorded before and after commit');
  assert.equal(document.activeElement?.dataset?.audioSlot, 'audio2', 'focus moves cleanly to remaining audio clip select button');
  assert.equal(document.activeElement?.tagName, 'BUTTON');

  // Backspace on the last remaining audio clip moves focus cleanly to audioTrack container
  const lastSelect = document.activeElement;
  const del2 = keydown(lastSelect, 'Backspace');
  assert.equal(del2.prevented, true);
  assert.equal(del2.stopped, true);
  assert.equal(editor.state.boxes.length, 2, 'video boxes still untouched');
  assert.equal(editor.state.audio_clips.length, 0);
  assert.equal(editor.state.reference_replacements, undefined, 'empty reference_replacements object deleted');
  assert.equal(document.activeElement, expanded.audioTrack, 'focus moves cleanly to lane container when empty');

  // Compact Timeline (AudioLanes) Delete/Backspace interception
  expanded.active = false;
  editor.state.audio_clips = [
    { slot: 'audio3', file: { filename: 'a3.wav' }, title: 'Track 3', start: 0, duration: 2, source_start: 0, source_duration: 4 },
  ];
  editor.commit();
  const compactSelect = findAll(editor.audioLanes.lanes, (n) => n.classList?.contains('h3ct-audio-select'))[0];
  assert.ok(compactSelect);
  compactSelect.focus();
  const compactDel = keydown(compactSelect, 'Delete');
  assert.equal(compactDel.prevented, true);
  assert.equal(compactDel.stopped, true);
  assert.equal(editor.state.audio_clips.length, 0);
  assert.equal(editor.state.boxes.length, 2);
  assert.equal(document.activeElement, editor.audioLanes.lanes, 'compact focus moves cleanly to lanes container when empty');
});

test('Read-only mode and unready prompt drafts disable audio keyboard nudging, trimming, and deletion while still blocking Delete bubbling', () => {
  setupDom();
  const state = {
    version: 1,
    prompt: 'Guards',
    boxes: [{ id: 'v1', frames: 96, exact: true, prompt: 'Clip 1', seed: 1, cut: true }],
    audio_clips: [
      { slot: 'audio1', title: 'Track 1', start: 1.0, duration: 2.0, source_start: 0.5, source_duration: 5.0 },
    ],
  };
  const { editor } = makeEditor(state);
  const expanded = new ExpandedTimeline(editor);
  editor.expandedTimeline = expanded;
  expanded.active = true;
  document.body.append(expanded.root);
  expanded.render();

  // Unready prompt drafts block nudge, trim, and delete
  editor.promptDraftsReady = () => false;
  const audioSelect = findAll(expanded.audioTrack, (n) => n.classList?.contains('h3cet-audio-select'))[0];
  const leftH = findAll(expanded.audioTrack, (n) => n.classList?.contains('h3cet-audio-handle') && n.classList?.contains('left'))[0];
  keydown(audioSelect, 'ArrowRight');
  assert.equal(editor.state.audio_clips[0].start, 1.0, 'nudge blocked when prompt drafts unready');
  keydown(leftH, 'ArrowRight');
  assert.equal(editor.state.audio_clips[0].start, 1.0, 'trim blocked when prompt drafts unready');
  const blockedDel = keydown(audioSelect, 'Delete');
  assert.equal(blockedDel.prevented, true, 'Delete still intercepted so video clip is not deleted');
  assert.equal(blockedDel.stopped, true);
  assert.equal(editor.state.audio_clips.length, 1, 'audio clip not deleted when prompt drafts unready');

  // Read-only mode blocks delete and omits trim handles
  editor.promptDraftsReady = () => true;
  Object.defineProperty(editor, 'readOnly', { value: ['Rendering'], configurable: true });
  expanded.render();
  const roSelect = findAll(expanded.audioTrack, (n) => n.classList?.contains('h3cet-audio-select'))[0];
  const roHandles = findAll(expanded.audioTrack, (n) => n.classList?.contains('h3cet-audio-handle'));
  assert.equal(roHandles.length, 0, 'trim handles omitted in read-only mode');
  const roDel = keydown(roSelect, 'Delete');
  assert.equal(roDel.prevented, true);
  assert.equal(roDel.stopped, true);
  assert.equal(editor.state.audio_clips.length, 1, 'audio clip not deleted in read-only mode');

  // Verify non-nested structure on Classic Timeline .h3ct-box and Expanded Timeline .h3cet-clip-card
  Object.defineProperty(editor, 'readOnly', { value: [], configurable: true });
  expanded.active = false;
  editor.renderTrack();
  const classicBox = findAll(editor.trackEl, (n) => n.classList?.contains('h3ct-box'))[0];
  assert.equal(classicBox.getAttribute('role'), 'group');
  assert.equal(classicBox.getAttribute('tabindex'), null);
  const classicSelect = findAll(classicBox, (n) => n.classList?.contains('h3ct-box-select'))[0];
  assert.equal(classicSelect?.tagName, 'BUTTON');
  assert.equal(classicSelect?.getAttribute('aria-pressed'), 'true');
  const classicSlider = findAll(classicBox, (n) => n.getAttribute?.('role') === 'slider')[0];
  assert.ok(classicSlider && classicSlider.parentNode === classicBox, 'classic slider is sibling of select button');

  expanded.active = true;
  expanded.render();
  const expCard = findAll(expanded.videoGrid, (n) => n.classList?.contains('h3cet-clip-card'))[0];
  assert.equal(expCard.getAttribute('role'), 'group');
  assert.equal(expCard.getAttribute('tabindex'), null);
  const expSelect = findAll(expCard, (n) => n.classList?.contains('h3cet-clip-select'))[0];
  assert.equal(expSelect?.tagName, 'BUTTON');
  assert.equal(expSelect?.getAttribute('aria-pressed'), 'true');
  const expHandle = findAll(expCard, (n) => n.classList?.contains('h3cet-edge-handle'))[0];
  assert.ok(expHandle && expHandle.parentNode === expCard, 'expanded edge handle is sibling of select button');
});

test('Expanded Timeline: range handles and ruler edges expose accessible sliders, clamp bounds, preserve focus, open steppers, and honor guards', () => {
  setupDom();
  const state = {
    version: 1,
    prompt: 'Range handles',
    boxes: [
      { id: 'r1', frames: 48, exact: true, prompt: 'Clip 1', seed: 1, cut: true },
      { id: 'r2', frames: 48, exact: true, prompt: 'Clip 2', seed: 2, cut: true },
    ],
  };
  const { editor } = makeEditor(state);
  const expanded = new ExpandedTimeline(editor);
  editor.expandedTimeline = expanded;
  expanded.active = true;
  document.body.append(expanded.root);

  // 1. Active [In, Out] range handles
  editor.setRange(10, 40);
  const inHandle = findAll(expanded.rulerBgLayer, (n) => n.classList?.contains('h3cet-range-handle') && n.classList?.contains('in'))[0];
  const outHandle = findAll(expanded.rulerBgLayer, (n) => n.classList?.contains('h3cet-range-handle') && n.classList?.contains('out'))[0];
  assert.ok(inHandle && outHandle, 'both range handles rendered');
  assertSliderAria(inHandle, 'expanded range In');
  assertSliderAria(outHandle, 'expanded range Out');
  assert.equal(inHandle.dataset.handleKey, 'expanded-range-in');
  assert.equal(outHandle.dataset.handleKey, 'expanded-range-out');
  assert.equal(inHandle.getAttribute('aria-describedby'), 'h3c-handle-hint-range');
  assert.equal(outHandle.getAttribute('aria-describedby'), 'h3c-handle-hint-range');
  assert.ok(document.getElementById('h3c-handle-hint-range')?.textContent.includes('Arrow'));
  assert.equal(inHandle.getAttribute('aria-valuemin'), '0');
  assert.equal(inHandle.getAttribute('aria-valuemax'), '39');
  assert.equal(inHandle.getAttribute('aria-valuenow'), '10');
  assert.equal(outHandle.getAttribute('aria-valuemin'), '11');
  assert.equal(outHandle.getAttribute('aria-valuemax'), '96');
  assert.equal(outHandle.getAttribute('aria-valuenow'), '40');

  inHandle.focus();
  keydown(inHandle, 'ArrowRight');
  assert.equal(editor.rangeIn, 11);
  assert.equal(document.activeElement?.dataset?.handleKey, 'expanded-range-in', 'focus preserved on Range In handle');
  assert.equal(document.activeElement?.getAttribute('aria-valuenow'), '11');

  keydown(document.activeElement, 'PageUp');
  assert.equal(editor.rangeIn, 21);

  // End on Range In clamps to rangeOut - 1 without collapsing rangeOut
  keydown(document.activeElement, 'End');
  assert.equal(editor.rangeIn, 39);
  assert.equal(editor.rangeOut, 40, 'rangeOut preserved when Range In hits max bound');

  // Home on Range Out clamps to rangeIn + 1 without collapsing rangeIn
  const liveOut = findAll(expanded.rulerBgLayer, (n) => n.classList?.contains('h3cet-range-handle') && n.classList?.contains('out'))[0];
  liveOut.focus();
  keydown(liveOut, 'Home');
  assert.equal(editor.rangeOut, 40);
  assert.equal(editor.rangeIn, 39, 'rangeIn preserved when Range Out hits min bound');

  keydown(document.activeElement, 'PageUp');
  assert.equal(editor.rangeOut, 50);

  // Single-pointer inline stepper works on range handle
  closeHandleStepper();
  const stepperTarget = findAll(expanded.rulerBgLayer, (n) => n.classList?.contains('h3cet-range-handle') && n.classList?.contains('out'))[0];
  stepperTarget.click();
  const rangeStepper = getActiveHandleStepper();
  assert.ok(rangeStepper, 'inline stepper opens on range handle click');
  const incBtn = findAll(rangeStepper, (n) => n.tagName === 'BUTTON' && n.dataset.step === 'inc')[0];
  incBtn.click();
  assert.equal(editor.rangeOut, 51);
  assert.equal(getActiveHandleStepper(), rangeStepper, 'stepper remains open after range re-render');
  keydown(stepperTarget, 'Escape');
  assert.equal(getActiveHandleStepper(), null);

  // 2. Single-bound ruler edge (In-only)
  editor.clearRange();
  editor.setRangeIn(15);
  const inEdge = findAll(expanded.rulerBgLayer, (n) => n.classList?.contains('h3cet-ruler-edge') && n.classList?.contains('is-in'))[0];
  assert.ok(inEdge, 'In-only ruler edge rendered');
  assertSliderAria(inEdge, 'expanded ruler edge In');
  assert.equal(inEdge.dataset.handleKey, 'expanded-range-in');
  assert.equal(inEdge.getAttribute('aria-describedby'), 'h3c-handle-hint-range');
  inEdge.focus();
  keydown(inEdge, 'ArrowRight');
  assert.equal(editor.rangeIn, 16);
  assert.equal(document.activeElement?.dataset?.handleKey, 'expanded-range-in', 'focus preserved on In ruler edge');

  closeHandleStepper();
  document.activeElement.click();
  const edgeStepper = getActiveHandleStepper();
  assert.ok(edgeStepper, 'inline stepper opens on ruler edge click');
  const coarseInc = findAll(edgeStepper, (n) => n.tagName === 'BUTTON' && n.dataset.step === 'coarse-inc')[0];
  coarseInc.click();
  assert.equal(editor.rangeIn, 26);
  closeHandleStepper();

  // 3. Single-bound ruler edge (Out-only)
  editor.clearRange();
  editor.setRangeOut(60);
  const outEdge = findAll(expanded.rulerBgLayer, (n) => n.classList?.contains('h3cet-ruler-edge') && n.classList?.contains('is-out'))[0];
  assert.ok(outEdge, 'Out-only ruler edge rendered');
  assertSliderAria(outEdge, 'expanded ruler edge Out');
  assert.equal(outEdge.dataset.handleKey, 'expanded-range-out');
  outEdge.focus();
  keydown(outEdge, 'ArrowLeft');
  assert.equal(editor.rangeOut, 59);
  assert.equal(document.activeElement?.dataset?.handleKey, 'expanded-range-out', 'focus preserved on Out ruler edge');
  closeHandleStepper();

  // 4. Guards: unready prompt drafts and read-only mode disable stepping and stepper popover
  editor.promptDraftsReady = () => false;
  expanded.render();
  const guardedEdge = findAll(expanded.rulerBgLayer, (n) => n.classList?.contains('h3cet-ruler-edge') && n.classList?.contains('is-out'))[0];
  assert.equal(guardedEdge.getAttribute('aria-disabled'), 'true');
  keydown(guardedEdge, 'ArrowLeft');
  assert.equal(editor.rangeOut, 59, 'keyboard stepping blocked when prompt drafts unready');
  guardedEdge.click();
  assert.equal(getActiveHandleStepper(), null, 'stepper popover blocked when prompt drafts unready');

  editor.promptDraftsReady = () => true;
  Object.defineProperty(editor, 'readOnly', { value: ['Rendering'], configurable: true });
  expanded.render();
  const roEdge = findAll(expanded.rulerBgLayer, (n) => n.classList?.contains('h3cet-ruler-edge') && n.classList?.contains('is-out'))[0];
  assert.equal(roEdge.getAttribute('aria-disabled'), 'true');
  keydown(roEdge, 'ArrowLeft');
  assert.equal(editor.rangeOut, 59, 'keyboard stepping blocked in read-only mode');
  roEdge.click();
  assert.equal(getActiveHandleStepper(), null, 'stepper popover blocked in read-only mode');
});

test('Expanded Timeline: SVG memory bus pills expose accessible button semantics, keyboard activation, and 24px handle target CSS', () => {
  setupDom();
  const state = {
    version: 1,
    prompt: 'Bus pills',
    boxes: [
      { id: 'b1', frames: 48, exact: true, prompt: 'Scene start', seed: 1, cut: true },
      { id: 'b2', frames: 48, exact: true, prompt: 'Same scene', seed: 2, cut: true, memory: 'scene' },
    ],
  };
  const { editor } = makeEditor(state);
  const expanded = new ExpandedTimeline(editor);
  editor.expandedTimeline = expanded;
  expanded.active = true;
  document.body.append(expanded.root);
  editor.select(1);

  assert.equal(expanded.topMemSvg.getAttribute('aria-hidden'), null, 'topMemSvg must not hide interactive bus pills with aria-hidden');
  const pill = findAll(expanded.topMemSvg, (n) => n.classList?.contains('h3cet-bus-pill') && n.style.display !== 'none')[0];
  assert.ok(pill, 'visible memory bus pill rendered');
  assert.equal(pill.getAttribute('role'), 'button');
  assert.equal(pill.getAttribute('tabindex'), '0');
  const ariaLabel = pill.getAttribute('aria-label');
  assert.ok(ariaLabel && ariaLabel.length > 0, 'bus pill has non-empty aria-label');
  const titleEl = findAll(pill, (n) => n.tagName?.toLowerCase() === 'title')[0];
  assert.equal(ariaLabel, titleEl?.textContent, 'bus pill aria-label matches title text');

  const opened = [];
  expanded.openClipComposer = (idx) => { opened.push(idx); };

  const enterRes = keydown(pill, 'Enter');
  assert.equal(enterRes.prevented, true, 'Enter prevents default on bus pill');
  assert.equal(enterRes.stopped, true, 'Enter stops propagation on bus pill');
  assert.deepEqual(opened, [1]);

  const spaceRes = keydown(pill, ' ');
  assert.equal(spaceRes.prevented, true, 'Space prevents default on bus pill');
  assert.equal(spaceRes.stopped, true, 'Space stops propagation so playback shortcut is not triggered');
  assert.deepEqual(opened, [1, 1]);

  // Verify focus-visible and 24px ::before hit-area CSS rules
  const handleCss = document.getElementById('h3c-accessible-handle-style')?.textContent ?? '';
  assert.match(handleCss, /\.h3cet-range-handle:focus-visible/);
  assert.match(handleCss, /\.h3cet-ruler-edge:focus-visible/);
  assert.match(handleCss, /\.h3cet-range-handle:focus-visible::after/);
  assert.match(handleCss, /\.h3cet-ruler-edge:focus-visible::after/);

  const hitRect = findAll(pill, (n) => n.tagName?.toLowerCase() === 'rect' && n.classList?.contains('h3cet-bus-pill-hit'))[0];
  assert.ok(hitRect, 'bus pill includes transparent 24px hit-target rect');
  assert.equal(hitRect.getAttribute('height'), '24', 'bus pill hit-target rect height is 24px');

  const expandedCss = document.getElementById('h3cet-style')?.textContent ?? '';
  assert.match(expandedCss, /\.h3cet-bus-pill:focus-visible\s+rect:not\(\.h3cet-bus-pill-hit\)\s*\{[^}]*stroke:/);
  assert.match(expandedCss, /\.h3cet-ruler-edge::before\s*\{[^}]*width:\s*var\(--h3c-target-min,\s*24px\)/);
  assert.match(expandedCss, /\.h3cet-range-handle::before\s*\{[^}]*width:\s*var\(--h3c-target-min,\s*24px\)/);
  assert.match(expandedCss, /\.h3cet-audio-handle\s*\{[^}]*width:\s*min\(var\(--h3c-target-min,\s*24px\),\s*35%\)/);
  assert.match(expandedCss, /\.h3cet-audio-handle\.left::after\s*\{[^}]*left:\s*3px/);
  assert.match(expandedCss, /\.h3cet-audio-handle\.right::after\s*\{[^}]*right:\s*3px/);
});
