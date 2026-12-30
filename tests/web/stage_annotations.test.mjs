import test from 'node:test';
import assert from 'node:assert/strict';
import { findAll, installDom } from './fake_dom.mjs';

function setupOverlayDom({ dispatchFocus = false, disabledBlur = false } = {}) {
  installDom();
  const body = document.createElement('body');
  document.body = body;
  document.activeElement = body;
  const listeners = new Map();
  document.addEventListener = (type, fn) => {
    if (!listeners.has(type)) listeners.set(type, []);
    listeners.get(type).push(fn);
  };
  document.removeEventListener = (type, fn) => {
    listeners.set(type, (listeners.get(type) ?? []).filter((item) => item !== fn));
  };
  document.dispatchEvent = (event) => {
    for (const fn of [...(listeners.get(event.type) ?? [])]) fn(event);
    return true;
  };

  const proto = Object.getPrototypeOf(document.createElement('div'));
  proto.setPointerCapture ??= () => {};
  proto.releasePointerCapture ??= () => {};
  proto.focus = function focus() {
    if (this.disabled) return;
    const prev = document.activeElement;
    document.activeElement = this;
    if (dispatchFocus && prev !== this) {
      this.dispatchEvent({ type: 'focus', target: this, relatedTarget: prev ?? null });
    }
  };
  proto.blur = function blur() {
    if (document.activeElement === this) document.activeElement = document.body;
  };
  if (disabledBlur) {
    Object.defineProperty(proto, 'disabled', {
      configurable: true,
      get() { return Boolean(this._disabled); },
      set(val) {
        this._disabled = Boolean(val);
        if (this._disabled && document.activeElement === this) {
          document.activeElement = document.body;
        }
      },
    });
  } else {
    delete proto.disabled;
  }
  proto.getBoundingClientRect ??= function getBoundingClientRect() {
    if (this._rect) return this._rect;
    return { left: 0, top: 0, right: 1600, bottom: 900, width: 1600, height: 900 };
  };

  const winListeners = new Map();
  globalThis.window = {
    addEventListener: (type, fn) => {
      if (!winListeners.has(type)) winListeners.set(type, []);
      winListeners.get(type).push(fn);
    },
    removeEventListener: (type, fn) => {
      winListeners.set(type, (winListeners.get(type) ?? []).filter((item) => item !== fn));
    },
    dispatchEvent: (event) => {
      for (const fn of [...(winListeners.get(event.type) ?? [])]) fn(event);
      return true;
    },
  };

  const observed = [];
  globalThis.ResizeObserver = class StubResizeObserver {
    constructor(cb) {
      this._cb = cb;
      this.targets = [];
      observed.push(this);
    }
    observe(el) { this.targets.push(el); }
    unobserve(el) { this.targets = this.targets.filter((t) => t !== el); }
    disconnect() { this.targets = []; this.disconnected = true; }
    trigger() { this._cb(); }
  };

  return { body, resizeObservers: observed };
}

test('test_normalize_and_evaluate_visual_boxes_parity', async () => {
  const {
    MAX_VISUAL_BOXES,
    MAX_BOX_NOTE_CHARS,
    MIN_BOX_SIZE,
    VISUAL_BOX_INTENTS,
    normalizeVisualBoxes,
    evaluateBoxAtFrame,
  } = await import('../../web/h3c_stage_annotations.mjs');

  assert.equal(MAX_VISUAL_BOXES, 8);
  assert.equal(MAX_BOX_NOTE_CHARS, 200);
  assert.equal(MIN_BOX_SIZE, 0.01);
  assert.deepEqual([...VISUAL_BOX_INTENTS], ['change', 'keep']);

  // Valid 8 boxes with change/keep and max-length 200 char note
  const eightBoxes = Array.from({ length: 8 }, (_, idx) => ({
    id: idx + 1,
    intent: idx % 2 === 0 ? 'change' : 'keep',
    note: `  ${'x'.repeat(200)}  `,
    keyframes: [{ frame: 0, bbox: [0.1, 0.2, 0.3, 0.4], visible: true }],
  }));
  const norm8 = normalizeVisualBoxes(eightBoxes, { minFrame: 0, maxFrame: 100, strict: true });
  assert.equal(norm8.length, 8);
  assert.equal(norm8[0].note.length, 200);
  assert.equal(norm8[0].intent, 'change');
  assert.equal(norm8[1].intent, 'keep');

  // Strict validation rejects > 8 boxes, duplicate ids, bad intent, > 200 char note, non-ascending frames, all-hidden, bad bbox
  assert.throws(() => normalizeVisualBoxes([
    ...eightBoxes,
    { id: 9, intent: 'change', note: '', keyframes: [{ frame: 0, bbox: [0.1, 0.1, 0.2, 0.2], visible: true }] },
  ], { strict: true }));

  assert.throws(() => normalizeVisualBoxes([
    { id: 1, intent: 'change', note: '', keyframes: [{ frame: 0, bbox: [0.1, 0.1, 0.2, 0.2], visible: true }] },
    { id: 1, intent: 'keep', note: '', keyframes: [{ frame: 0, bbox: [0.2, 0.2, 0.2, 0.2], visible: true }] },
  ], { strict: true }));

  assert.throws(() => normalizeVisualBoxes([
    { id: 1, intent: 'remove', note: '', keyframes: [{ frame: 0, bbox: [0.1, 0.1, 0.2, 0.2], visible: true }] },
  ], { strict: true }));

  assert.throws(() => normalizeVisualBoxes([
    { id: 1, intent: 'change', note: 'a'.repeat(201), keyframes: [{ frame: 0, bbox: [0.1, 0.1, 0.2, 0.2], visible: true }] },
  ], { strict: true }));

  assert.throws(() => normalizeVisualBoxes([
    {
      id: 1,
      intent: 'change',
      note: '',
      keyframes: [
        { frame: 20, bbox: [0.1, 0.1, 0.2, 0.2], visible: true },
        { frame: 20, bbox: [0.2, 0.2, 0.2, 0.2], visible: true },
      ],
    },
  ], { strict: true }));

  assert.throws(() => normalizeVisualBoxes([
    {
      id: 1,
      intent: 'change',
      note: '',
      keyframes: [{ frame: 10, bbox: null, visible: false }],
    },
  ], { strict: true }));

  assert.throws(() => normalizeVisualBoxes([
    {
      id: 1,
      intent: 'change',
      note: '',
      keyframes: [{ frame: 10, bbox: [0.95, 0.1, 0.2, 0.2], visible: true }],
    },
  ], { strict: true }));

  // Non-strict clamps note to 200 chars and skips out-of-range/invalid items cleanly
  const sliverNorm = normalizeVisualBoxes([
    {
      id: 1,
      intent: 'change',
      note: 'edge sliver',
      keyframes: [{ frame: 10, bbox: [0.99005, 0.99005, 0.01, 0.01], visible: true }],
    },
  ], { minFrame: 0, maxFrame: 100, strict: true });
  const [sx, sy, sw, sh] = sliverNorm[0].keyframes[0].bbox;
  assert.ok(sx >= 0 && sy >= 0);
  assert.ok(sw >= MIN_BOX_SIZE && sh >= MIN_BOX_SIZE);
  assert.ok(sx + sw <= 1, `expected x+w <= 1, got ${sx + sw}`);
  assert.ok(sy + sh <= 1, `expected y+h <= 1, got ${sy + sh}`);

  const lenient = normalizeVisualBoxes([
    {
      id: 1,
      intent: 'change',
      note: 'y'.repeat(240),
      keyframes: [
        { frame: 20, bbox: [0.2, 0.2, 0.2, 0.2], visible: true },
        { frame: 10, bbox: [0.1, 0.1, 0.2, 0.2], visible: true },
      ],
    },
  ], { minFrame: 0, maxFrame: 100, strict: false });
  assert.equal(lenient.length, 1);
  assert.equal(lenient[0].note.length, 200);
  assert.deepEqual(lenient[0].keyframes.map((k) => k.frame), [10, 20]);

  // Linear interpolation & clamping outside endpoints
  const movingBox = {
    id: 1,
    intent: 'change',
    note: 'moving target',
    keyframes: [
      { frame: 10, bbox: [0.1, 0.2, 0.2, 0.4], visible: true },
      { frame: 30, bbox: [0.5, 0.4, 0.4, 0.2], visible: true },
    ],
  };
  const before = evaluateBoxAtFrame(movingBox, 0);
  assert.equal(before.visible, true);
  assert.equal(before.isKeyframe, false);
  assert.deepEqual(before.bbox, [0.1, 0.2, 0.2, 0.4]);

  const atStart = evaluateBoxAtFrame(movingBox, 10);
  assert.equal(atStart.visible, true);
  assert.equal(atStart.isKeyframe, true);
  assert.deepEqual(atStart.bbox, [0.1, 0.2, 0.2, 0.4]);

  const mid = evaluateBoxAtFrame(movingBox, 20);
  assert.equal(mid.visible, true);
  assert.equal(mid.isKeyframe, false);
  assert.ok(Math.abs(mid.bbox[0] - 0.3) < 1e-9);
  assert.ok(Math.abs(mid.bbox[1] - 0.3) < 1e-9);
  assert.ok(Math.abs(mid.bbox[2] - 0.3) < 1e-9);
  assert.ok(Math.abs(mid.bbox[3] - 0.3) < 1e-9);

  const after = evaluateBoxAtFrame(movingBox, 60);
  assert.equal(after.visible, true);
  assert.equal(after.isKeyframe, false);
  assert.deepEqual(after.bbox, [0.5, 0.4, 0.4, 0.2]);

  // Occlusion hold-forward: k0(vis=true) -> k1(vis=false) -> k2(vis=true)
  const occludedBox = {
    id: 2,
    intent: 'keep',
    note: 'passes behind pillar',
    keyframes: [
      { frame: 10, bbox: [0.1, 0.2, 0.2, 0.3], visible: true },
      { frame: 20, bbox: null, visible: false },
      { frame: 30, bbox: [0.6, 0.2, 0.2, 0.3], visible: true },
    ],
  };
  const preHide = evaluateBoxAtFrame(occludedBox, 15);
  assert.equal(preHide.visible, true);
  assert.equal(preHide.isKeyframe, false);
  assert.deepEqual(preHide.bbox, [0.1, 0.2, 0.2, 0.3]);

  const atHide = evaluateBoxAtFrame(occludedBox, 20);
  assert.equal(atHide.visible, false);
  assert.equal(atHide.bbox, null);
  assert.equal(atHide.isKeyframe, true);

  const duringHide = evaluateBoxAtFrame(occludedBox, 25);
  assert.equal(duringHide.visible, false);
  assert.equal(duringHide.bbox, null);
  assert.equal(duringHide.isKeyframe, false);

  const reappear = evaluateBoxAtFrame(occludedBox, 30);
  assert.equal(reappear.visible, true);
  assert.equal(reappear.isKeyframe, true);
  assert.deepEqual(reappear.bbox, [0.6, 0.2, 0.2, 0.3]);
});

test('test_upsert_and_delete_box_keyframe', async () => {
  const {
    upsertBoxKeyframe,
    deleteBoxKeyframe,
  } = await import('../../web/h3c_stage_annotations.mjs');

  const initial = {
    id: 1,
    intent: 'change',
    note: 'subject',
    keyframes: [
      { frame: 10, bbox: [0.1, 0.1, 0.2, 0.2], visible: true },
      { frame: 30, bbox: [0.4, 0.4, 0.2, 0.2], visible: true },
    ],
  };

  // Dragging at a new frame inserts a sorted keyframe without mutating original
  const inserted = upsertBoxKeyframe(initial, 20, { bbox: [0.25, 0.25, 0.2, 0.2], visible: true });
  assert.deepEqual(inserted.keyframes.map((k) => k.frame), [10, 20, 30]);
  assert.deepEqual(initial.keyframes.map((k) => k.frame), [10, 30]);

  // Dragging on an existing keyframe updates in place
  const updated = upsertBoxKeyframe(inserted, 20, { bbox: [0.3, 0.35, 0.22, 0.24] });
  assert.deepEqual(updated.keyframes.map((k) => k.frame), [10, 20, 30]);
  assert.deepEqual(updated.keyframes[1].bbox, [0.3, 0.35, 0.22, 0.24]);
  assert.equal(updated.keyframes[1].visible, true);

  // Deleting non-last visible keyframes succeeds
  const afterDel1 = deleteBoxKeyframe(updated, 30);
  assert.deepEqual(afterDel1.keyframes.map((k) => k.frame), [10, 20]);
  const afterDel2 = deleteBoxKeyframe(afterDel1, 20);
  assert.deepEqual(afterDel2.keyframes.map((k) => k.frame), [10]);

  // Add a hidden keyframe at f25; deleting f10 (last remaining visible: true keyframe) is blocked!
  const withHidden = upsertBoxKeyframe(afterDel2, 25, { visible: false });
  assert.deepEqual(withHidden.keyframes.map((k) => [k.frame, k.visible]), [[10, true], [25, false]]);

  const blockedDelete = deleteBoxKeyframe(withHidden, 10);
  assert.deepEqual(blockedDelete.keyframes.map((k) => [k.frame, k.visible]), [[10, true], [25, false]]);

  // Hiding the last remaining visible keyframe is also blocked
  const blockedHide = upsertBoxKeyframe(withHidden, 10, { visible: false });
  assert.equal(blockedHide.keyframes[0].visible, true);

  // Deleting the hidden keyframe succeeds
  const delHidden = deleteBoxKeyframe(withHidden, 25);
  assert.deepEqual(delHidden.keyframes.map((k) => k.frame), [10]);
});

test('test_compute_video_content_rect_letterbox_pillarbox_and_unloaded', async () => {
  const { computeVideoContentRect } = await import('../../web/h3c_stage_annotations.mjs');

  const stageRect = { left: 0, top: 0, width: 1600, height: 900 };
  const videoRect = { left: 0, top: 0, width: 1600, height: 900 };

  // 9:16 vertical video (540x960) inside 1600x900 stage -> pillarboxed
  const pillar = computeVideoContentRect(stageRect, videoRect, 540, 960);
  assert.deepEqual(pillar, { left: 546.875, top: 0, width: 506.25, height: 900 });

  // 2.39:1 scope video (1912x800) inside 1600x900 stage -> letterboxed
  const letter = computeVideoContentRect(stageRect, videoRect, 1912, 800);
  assert.equal(letter.left, 0);
  assert.equal(letter.width, 1600);
  assert.ok(letter.top > 0);
  assert.ok(Math.abs(letter.height - (1600 / (1912 / 800))) < 1e-6);
  assert.ok(Math.abs(letter.top * 2 + letter.height - 900) < 1e-6);

  // Unloaded video (videoWidth === 0 or videoHeight === 0) returns outer videoRect relative to stageRect with zero NaN
  const offsetStage = { left: 100, top: 50, width: 1600, height: 900 };
  const offsetVideo = { left: 120, top: 65, width: 1560, height: 870 };
  const unloadedW = computeVideoContentRect(offsetStage, offsetVideo, 0, 960);
  assert.deepEqual(unloadedW, { left: 20, top: 15, width: 1560, height: 870 });
  for (const v of Object.values(unloadedW)) assert.ok(Number.isFinite(v));

  const unloadedH = computeVideoContentRect(offsetStage, offsetVideo, 540, 0);
  assert.deepEqual(unloadedH, { left: 20, top: 15, width: 1560, height: 870 });
  for (const v of Object.values(unloadedH)) assert.ok(Number.isFinite(v));
});

test('test_split_and_trim_rebase_visual_boxes', async () => {
  const model = await import('../../web/h3c_timeline_model.mjs');

  const state = model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Street scene.',
    boxes: [{
      id: 'b1',
      frames: 100,
      source_take: 'BASE_T1',
      patches: [{
        id: 'p1',
        kind: 'ai_chunk',
        in_frame: 10,
        out_frame: 90,
        prompt: 'Remove duplicate.',
        lock_to_boxes: true,
        visual_boxes: [
          {
            id: 1,
            intent: 'change',
            note: 'spanning target',
            keyframes: [
              { frame: 20, bbox: [0.1, 0.2, 0.2, 0.3], visible: true },
              { frame: 80, bbox: [0.5, 0.2, 0.2, 0.3], visible: true },
            ],
          },
          {
            id: 2,
            intent: 'keep',
            note: 'hidden after f40',
            keyframes: [
              { frame: 20, bbox: [0.6, 0.3, 0.2, 0.3], visible: true },
              { frame: 40, bbox: null, visible: false },
            ],
          },
        ],
      }],
    }],
  }));

  // Preserves visual_boxes and lock_to_boxes without adding any new timeline.requires flag
  const serialized = JSON.parse(model.serialize(state));
  assert.deepEqual(serialized.requires, [model.CLIP_EDITS_FEATURE]);
  assert.equal(state.boxes[0].patches[0].lock_to_boxes, true);
  assert.equal(state.boxes[0].patches[0].visual_boxes.length, 2);

  // Split rendered clip at cut frame 50 across patch [10, 90)
  const splitRendered = structuredClone(state);
  model.splitClipAt(splitRendered, 0, 50, 'BASE_T1');
  assert.equal(splitRendered.boxes.length, 2);

  const leftPatch = splitRendered.boxes[0].patches[0];
  const rightPatch = splitRendered.boxes[1].patches[0];
  assert.equal(leftPatch.in_frame, 10);
  assert.equal(leftPatch.out_frame, 50);
  assert.equal(rightPatch.in_frame, 50);
  assert.equal(rightPatch.out_frame, 90);

  // Left half retains both boxes (box #1 interpolated to f49, box #2 visible at f20 then hidden at f40)
  assert.deepEqual(leftPatch.visual_boxes.map((b) => b.id), [1, 2]);
  assert.deepEqual(leftPatch.visual_boxes[0].keyframes.map((k) => k.frame), [20, 49]);
  assert.deepEqual(leftPatch.visual_boxes[1].keyframes.map((k) => [k.frame, k.visible]), [[20, true], [40, false]]);

  // Right half keeps box #1 (interpolated at f50 -> f80) and DROPS box #2 (all surviving keyframes hidden)
  assert.deepEqual(rightPatch.visual_boxes.map((b) => b.id), [1]);
  assert.deepEqual(rightPatch.visual_boxes[0].keyframes.map((k) => k.frame), [50, 80]);
  assert.ok(Math.abs(rightPatch.visual_boxes[0].keyframes[0].bbox[0] - 0.3) < 1e-6);

  // Split unrendered clip also rebases & shifts visual_boxes cleanly
  const unrendered = model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Street scene.',
    boxes: [{
      id: 'b1',
      frames: 100,
      patches: [{
        id: 'p1',
        kind: 'ai_chunk',
        in_frame: 10,
        out_frame: 90,
        visual_boxes: [{
          id: 1,
          intent: 'change',
          note: 'single',
          keyframes: [
            { frame: 20, bbox: [0.1, 0.2, 0.2, 0.3], visible: true },
            { frame: 80, bbox: [0.5, 0.2, 0.2, 0.3], visible: true },
          ],
        }],
      }],
    }],
  }));
  model.splitClipAt(unrendered, 0, 50);
  assert.deepEqual(unrendered.boxes[0].patches[0].visual_boxes[0].keyframes.map((k) => k.frame), [20, 49]);
  assert.deepEqual(unrendered.boxes[1].patches[0].visual_boxes[0].keyframes.map((k) => k.frame), [0, 30]);

  // Trimming a patch's [in_frame, out_frame) clamps a single-keyframe box inside the new range
  const trimState = model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Trim test.',
    boxes: [{
      id: 'b1',
      frames: 100,
      patches: [{
        id: 'p1',
        kind: 'ai_chunk',
        in_frame: 10,
        out_frame: 80,
        lock_to_boxes: true,
        visual_boxes: [{
          id: 1,
          intent: 'change',
          note: 'single kf at f15',
          keyframes: [{ frame: 15, bbox: [0.2, 0.2, 0.3, 0.3], visible: true }],
        }],
      }],
    }],
  }));
  const trimmed = model.updatePatch(trimState, 0, 'p1', { in_frame: 30, out_frame: 70 });
  assert.equal(trimmed.visual_boxes.length, 1);
  assert.deepEqual(trimmed.visual_boxes[0].keyframes, [{
    frame: 30,
    bbox: [0.2, 0.2, 0.3, 0.3],
    visible: true,
  }]);

  // Switching kind to 'audio_patch' strips visual_boxes and lock_to_boxes
  const audioPatch = model.updatePatch(trimState, 0, 'p1', { kind: 'audio_patch', audio_mode: 'mute' });
  assert.equal(audioPatch.kind, 'audio_patch');
  assert.equal(audioPatch.visual_boxes, null);
  assert.equal(audioPatch.lock_to_boxes, false);

  // Split/trim rebase clears lock_to_boxes when zero "change" boxes survive (either null or keep-only) while preserving spatial_mask
  const maskStub = {
    file: { filename: 'box_mask.png', subfolder: 'h3_previews', type: 'output' },
    feather_px: 16,
    invert: false,
  };
  const splitKeepOnlyState = model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Split lock clear test.',
    boxes: [{
      id: 'b1',
      frames: 100,
      source_take: 'BASE_T1',
      patches: [{
        id: 'p1',
        kind: 'ai_chunk',
        in_frame: 10,
        out_frame: 90,
        lock_to_boxes: true,
        spatial_mask: maskStub,
        visual_boxes: [
          {
            id: 1,
            intent: 'change',
            note: 'hidden after f40',
            keyframes: [
              { frame: 20, bbox: [0.1, 0.2, 0.2, 0.3], visible: true },
              { frame: 40, bbox: null, visible: false },
            ],
          },
          {
            id: 2,
            intent: 'keep',
            note: 'persists across split',
            keyframes: [{ frame: 20, bbox: [0.6, 0.3, 0.2, 0.3], visible: true }],
          },
        ],
      }],
    }],
  }));
  model.splitClipAt(splitKeepOnlyState, 0, 50, 'BASE_T1');
  const leftSplit = splitKeepOnlyState.boxes[0].patches[0];
  const rightSplit = splitKeepOnlyState.boxes[1].patches[0];
  assert.equal(leftSplit.lock_to_boxes, true);
  assert.deepEqual(rightSplit.visual_boxes.map((b) => b.id), [2]);
  assert.equal(rightSplit.lock_to_boxes, false);
  assert.equal(rightSplit.spatial_mask?.file?.filename, 'box_mask.png');

  // Trimming span so ALL boxes drop clears lock_to_boxes while preserving spatial_mask
  const trimDropAllState = model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Trim lock clear test.',
    boxes: [{
      id: 'b1',
      frames: 100,
      patches: [{
        id: 'p1',
        kind: 'ai_chunk',
        in_frame: 10,
        out_frame: 90,
        lock_to_boxes: true,
        spatial_mask: maskStub,
        visual_boxes: [{
          id: 1,
          intent: 'change',
          note: 'hidden after f30',
          keyframes: [
            { frame: 15, bbox: [0.1, 0.2, 0.2, 0.3], visible: true },
            { frame: 30, bbox: null, visible: false },
          ],
        }],
      }],
    }],
  }));
  const trimmedDropAll = model.updatePatch(trimDropAllState, 0, 'p1', { in_frame: 40, out_frame: 80 });
  assert.equal(trimmedDropAll.visual_boxes, null);
  assert.equal(trimmedDropAll.lock_to_boxes, false);
  assert.equal(trimmedDropAll.spatial_mask?.file?.filename, 'box_mask.png');
});

test('test_overlay_note_input_is_xss_safe_and_enforces_200_chars', async () => {
  const { body, resizeObservers } = setupOverlayDom();
  const { StageAnnotationsOverlay } = await import('../../web/h3c_stage_annotations.mjs');

  const stage = document.createElement('div');
  stage._rect = { left: 0, top: 0, width: 1600, height: 900 };
  body.append(stage);

  const video = document.createElement('video');
  video._rect = { left: 0, top: 0, width: 1600, height: 900 };
  video.videoWidth = 540;
  video.videoHeight = 960;
  stage.append(video);

  const xssPayload = '<img src=x onerror=alert(1)>';
  let latestBoxes = null;
  let closed = false;
  const overlay = new StageAnnotationsOverlay();
  overlay.open({
    stage,
    getVideo: () => video,
    getFrame: () => 12,
    minFrame: 0,
    maxFrame: 100,
    boxes: [{
      id: 1,
      intent: 'change',
      note: xssPayload,
      keyframes: [{ frame: 12, bbox: [0.1, 0.2, 0.3, 0.4], visible: true }],
    }],
    readOnly: false,
    onChange: (next) => { latestBoxes = next; },
    onClose: () => { closed = true; },
  });

  assert.equal(overlay.isOpen(), true);
  assert.ok(resizeObservers.length >= 1);

  // Zero injected <img> or <script> elements anywhere inside the overlay
  const injected = findAll(stage, (el) => el.tagName === 'IMG' || el.tagName === 'SCRIPT');
  assert.deepEqual(injected, []);

  // Badge renders XSS string safely as literal textContent
  const badges = findAll(stage, (el) => el.classList?.contains('h3csa-badge'));
  assert.equal(badges.length, 1);
  assert.ok(badges[0].textContent.includes('#1'));
  assert.ok(badges[0].textContent.includes(xssPayload));

  // Surface aligns to letterbox-accurate 9:16 pillarbox rect
  const surface = findAll(stage, (el) => el.classList?.contains('h3csa-surface'))[0];
  assert.ok(surface);
  assert.equal(surface.style.left, '546.875px');
  assert.equal(surface.style.width, '506.25px');
  assert.equal(surface.style.height, '900px');

  // Note input enforces maxlength=200 and clamps longer values to 200 chars
  const noteInput = findAll(stage, (el) => el.tagName === 'INPUT' && el.classList?.contains('h3csa-note'))[0];
  assert.ok(noteInput);
  assert.equal(noteInput.getAttribute('maxlength'), '200');
  assert.equal(noteInput.value, xssPayload);

  const overlong = 'z'.repeat(250);
  noteInput.value = overlong;
  noteInput.fire('input');
  assert.ok(Array.isArray(latestBoxes));
  assert.equal(latestBoxes[0].note.length, 200);
  assert.equal(noteInput.value.length, 200);

  // Escape closes overlay cleanly and disconnects ResizeObserver
  document.dispatchEvent({ type: 'keydown', key: 'Escape', preventDefault() {}, stopPropagation() {} });
  assert.equal(overlay.isOpen(), false);
  assert.equal(closed, true);
  assert.equal(resizeObservers[0].disconnected, true);
});

test('test_overlay_interactive_drag_resize_occlusion_and_keyboard', async () => {
  const { body, resizeObservers } = setupOverlayDom();
  const { StageAnnotationsOverlay } = await import('../../web/h3c_stage_annotations.mjs');

  const stage = document.createElement('div');
  stage._rect = { left: 100, top: 50, width: 1000, height: 500 };
  body.append(stage);

  const video = document.createElement('video');
  video._rect = { left: 100, top: 50, width: 1000, height: 500 };
  video.videoWidth = 1000;
  video.videoHeight = 500;
  stage.append(video);

  let frame = 10;
  let boxes = [];
  const overlay = new StageAnnotationsOverlay();
  overlay.open({
    stage,
    getVideo: () => video,
    getFrame: () => frame,
    minFrame: 0,
    maxFrame: 100,
    boxes,
    onChange: (next) => { boxes = next; },
  });

  const surface = findAll(stage, (el) => el.classList?.contains('h3csa-surface'))[0];
  const overlayEl = findAll(stage, (el) => el.classList?.contains('h3csa-overlay'))[0];
  assert.ok(surface);
  assert.ok(overlayEl);

  // Drag-create box #1 from (0.1, 0.2) -> (0.4, 0.6) in content rect (left=100, top=50, w=1000, h=500)
  surface.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 1, target: surface, clientX: 200, clientY: 150, preventDefault() {} });
  surface.dispatchEvent({ type: 'pointermove', pointerId: 1, target: surface, clientX: 500, clientY: 350 });
  surface.dispatchEvent({ type: 'pointerup', pointerId: 1, target: surface, clientX: 500, clientY: 350 });

  assert.equal(boxes.length, 1);
  assert.equal(boxes[0].id, 1);
  assert.equal(boxes[0].intent, 'change');
  assert.equal(boxes[0].keyframes.length, 1);
  assert.equal(boxes[0].keyframes[0].frame, 10);
  assert.ok(Math.abs(boxes[0].keyframes[0].bbox[0] - 0.1) < 1e-6);
  assert.ok(Math.abs(boxes[0].keyframes[0].bbox[1] - 0.2) < 1e-6);
  assert.ok(Math.abs(boxes[0].keyframes[0].bbox[2] - 0.3) < 1e-6);
  assert.ok(Math.abs(boxes[0].keyframes[0].bbox[3] - 0.4) < 1e-6);

  // Switch frame to f30, drag-move box #1 by (+0.1, +0.05) -> inserts sorted keyframe at f30
  frame = 30;
  overlay.syncFrame(30);
  const boxEl = findAll(surface, (el) => el.classList?.contains('h3csa-box'))[0];
  assert.ok(boxEl);
  surface.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 2, target: boxEl, clientX: 300, clientY: 200, preventDefault() {} });
  surface.dispatchEvent({ type: 'pointermove', pointerId: 2, target: boxEl, clientX: 400, clientY: 225 });
  surface.dispatchEvent({ type: 'pointerup', pointerId: 2, target: boxEl, clientX: 400, clientY: 225 });
  assert.deepEqual(boxes[0].keyframes.map((k) => k.frame), [10, 30]);
  assert.ok(Math.abs(boxes[0].keyframes[1].bbox[0] - 0.2) < 1e-6);
  assert.ok(Math.abs(boxes[0].keyframes[1].bbox[1] - 0.25) < 1e-6);

  // 8-handle resize: drag 'se' handle (+0.1, +0.1) at f30 -> updates f30 keyframe in place
  const handles = findAll(surface, (el) => el.classList?.contains('h3csa-handle'));
  assert.equal(handles.length, 8);
  const seHandle = handles.find((h) => h.dataset.handle === 'se');
  surface.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 3, target: seHandle, clientX: 600, clientY: 375, preventDefault() {} });
  surface.dispatchEvent({ type: 'pointermove', pointerId: 3, target: seHandle, clientX: 700, clientY: 425 });
  surface.dispatchEvent({ type: 'pointerup', pointerId: 3, target: seHandle, clientX: 700, clientY: 425 });
  assert.deepEqual(boxes[0].keyframes.map((k) => k.frame), [10, 30]);
  assert.ok(Math.abs(boxes[0].keyframes[1].bbox[2] - 0.4) < 1e-6);
  assert.ok(Math.abs(boxes[0].keyframes[1].bbox[3] - 0.5) < 1e-6);

  // Hide at f30 toggle (allowed because f10 is still visible)
  const hideBtn = findAll(stage, (el) => el.dataset?.saAction === 'toggle-visible')[0];
  assert.equal(hideBtn.disabled, false);
  hideBtn.click();
  assert.equal(boxes[0].keyframes[1].visible, false);

  // Delete keyframe at f30
  const delKfBtn = findAll(stage, (el) => el.dataset?.saAction === 'delete-keyframe')[0];
  assert.equal(delKfBtn.disabled, false);
  delKfBtn.click();
  assert.deepEqual(boxes[0].keyframes.map((k) => k.frame), [10]);

  // Arrow-key nudge +/-0.005 on f10
  frame = 10;
  overlay.syncFrame(10);
  const beforeX = boxes[0].keyframes[0].bbox[0];
  overlayEl.dispatchEvent({ type: 'keydown', key: 'ArrowRight', target: overlayEl, preventDefault() {}, stopPropagation() {} });
  assert.ok(Math.abs(boxes[0].keyframes[0].bbox[0] - (beforeX + 0.005)) < 1e-9);

  // Delete key while focused inside note input does NOT delete box
  const noteInput = findAll(stage, (el) => el.classList?.contains('h3csa-note'))[0];
  noteInput.focus();
  overlayEl.dispatchEvent({ type: 'keydown', key: 'Delete', target: noteInput, preventDefault() {}, stopPropagation() {} });
  assert.equal(boxes.length, 1);

  // Delete key outside text input deletes selected box
  noteInput.blur();
  overlayEl.dispatchEvent({ type: 'keydown', key: 'Delete', target: overlayEl, preventDefault() {}, stopPropagation() {} });
  assert.equal(boxes.length, 0);

  // loadedmetadata + ResizeObserver update content rect dynamically
  video.videoWidth = 500;
  video.videoHeight = 1000;
  video.fire('loadedmetadata');
  assert.equal(surface.style.width, '250px');
  assert.equal(surface.style.left, '375px');

  stage._rect = { left: 100, top: 50, width: 800, height: 400 };
  video._rect = { left: 100, top: 50, width: 800, height: 400 };
  resizeObservers[0].trigger();
  assert.equal(surface.style.width, '200px');
  assert.equal(surface.style.left, '300px');

  overlay.close();
});

test('test_overlay_survives_pointer_capture_errors_on_cancel_and_move', async () => {
  const { body } = setupOverlayDom();
  const { StageAnnotationsOverlay } = await import('../../web/h3c_stage_annotations.mjs');

  const stage = document.createElement('div');
  stage._rect = { left: 0, top: 0, width: 1000, height: 500 };
  body.append(stage);

  const video = document.createElement('video');
  video._rect = { left: 0, top: 0, width: 1000, height: 500 };
  video.videoWidth = 1000;
  video.videoHeight = 500;
  stage.append(video);

  let changeCount = 0;
  let boxes = [{
    id: 1,
    intent: 'change',
    note: 'existing',
    keyframes: [{ frame: 5, bbox: [0.1, 0.1, 0.2, 0.2], visible: true }],
  }];

  const overlay = new StageAnnotationsOverlay();
  overlay.open({
    stage,
    getVideo: () => video,
    getFrame: () => 5,
    minFrame: 0,
    maxFrame: 100,
    boxes,
    onChange: (next) => {
      changeCount += 1;
      boxes = next;
    },
  });

  const surface = findAll(stage, (el) => el.classList?.contains('h3csa-surface'))[0];
  assert.ok(surface);

  const notFound = () => {
    const err = new Error('No active pointer with the given id is found.');
    err.name = 'NotFoundError';
    return err;
  };
  surface.setPointerCapture = () => { throw notFound(); };
  surface.releasePointerCapture = () => { throw notFound(); };

  // 1) pointercancel during drag-create must NOT throw and must remove .h3csa-draft & reset drag state
  assert.doesNotThrow(() => {
    surface.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 7, target: surface, clientX: 500, clientY: 200, preventDefault() {} });
    surface.dispatchEvent({ type: 'pointermove', pointerId: 7, target: surface, clientX: 700, clientY: 350 });
  });
  assert.equal(findAll(surface, (el) => el.classList?.contains('h3csa-draft')).length, 1);

  assert.doesNotThrow(() => {
    surface.dispatchEvent({ type: 'pointercancel', pointerId: 7, target: surface, clientX: 700, clientY: 350 });
  });
  assert.equal(findAll(surface, (el) => el.classList?.contains('h3csa-draft')).length, 0);
  assert.equal(boxes.length, 1);
  assert.equal(changeCount, 0);

  // Subsequent pointermove after cancel must be a clean no-op (drag state reset)
  assert.doesNotThrow(() => {
    surface.dispatchEvent({ type: 'pointermove', pointerId: 7, target: surface, clientX: 800, clientY: 400 });
  });
  assert.equal(findAll(surface, (el) => el.classList?.contains('h3csa-draft')).length, 0);

  // 2) lost-capture pointerup during drag-move must NOT throw and MUST still emit onChange
  const boxEl = findAll(surface, (el) => el.classList?.contains('h3csa-box'))[0];
  assert.ok(boxEl);
  assert.doesNotThrow(() => {
    surface.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 8, target: boxEl, clientX: 150, clientY: 100, preventDefault() {} });
    surface.dispatchEvent({ type: 'pointermove', pointerId: 8, target: boxEl, clientX: 250, clientY: 150 });
    surface.dispatchEvent({ type: 'pointerup', pointerId: 8, target: boxEl, clientX: 250, clientY: 150 });
  });
  assert.equal(changeCount, 1);
  assert.ok(Math.abs(boxes[0].keyframes[0].bbox[0] - 0.2) < 1e-6);
  assert.ok(Math.abs(boxes[0].keyframes[0].bbox[1] - 0.2) < 1e-6);

  overlay.close();
});

test('test_overlay_keyboard_creation_selection_resize_and_focus_restoration', async () => {
  const { body } = setupOverlayDom();
  const { StageAnnotationsOverlay, MAX_VISUAL_BOXES } = await import('../../web/h3c_stage_annotations.mjs');

  const stage = document.createElement('div');
  stage._rect = { left: 0, top: 0, width: 1000, height: 500 };
  body.append(stage);

  const video = document.createElement('video');
  video._rect = { left: 0, top: 0, width: 1000, height: 500 };
  video.videoWidth = 1000;
  video.videoHeight = 500;
  stage.append(video);

  let frame = 10;
  let boxes = [];
  const overlay = new StageAnnotationsOverlay();
  overlay.open({
    stage,
    getVideo: () => video,
    getFrame: () => frame,
    minFrame: 0,
    maxFrame: 100,
    boxes,
    onChange: (next) => { boxes = next; },
  });

  const surface = findAll(stage, (el) => el.classList?.contains('h3csa-surface'))[0];
  const overlayEl = findAll(stage, (el) => el.classList?.contains('h3csa-overlay'))[0];
  const addBoxBtn = findAll(stage, (el) => el.dataset?.saAction === 'add-box')[0];
  assert.ok(addBoxBtn);
  assert.equal(addBoxBtn.disabled, false);

  // 1) Add box creates centered [0.35, 0.35, 0.30, 0.30], selects it, and focuses the new .h3csa-box
  addBoxBtn.click();
  assert.equal(boxes.length, 1);
  assert.deepEqual(boxes[0].keyframes[0].bbox, [0.35, 0.35, 0.3, 0.3]);
  assert.equal(document.activeElement?.classList?.contains('h3csa-box'), true);
  assert.equal(document.activeElement?.dataset?.boxId, '1');
  assert.equal(document.activeElement?.getAttribute('aria-pressed'), 'true');

  // Second Add box staggers position so it does not overlap identically
  addBoxBtn.click();
  assert.equal(boxes.length, 2);
  assert.notDeepEqual(boxes[1].keyframes[0].bbox, boxes[0].keyframes[0].bbox);
  assert.equal(document.activeElement?.dataset?.boxId, '2');

  // 2) Enter and Space select a focused .h3csa-box and prevent Space scrolling
  const box1El = findAll(surface, (el) => el.classList?.contains('h3csa-box') && el.dataset?.boxId === '1')[0];
  assert.equal(box1El.getAttribute('aria-pressed'), 'false');
  box1El.focus();
  let spacePrevented = false;
  overlayEl.dispatchEvent({
    type: 'keydown',
    key: ' ',
    target: box1El,
    preventDefault() { spacePrevented = true; },
    stopPropagation() {},
  });
  assert.equal(spacePrevented, true);
  assert.equal(document.activeElement?.dataset?.boxId, '1');
  assert.equal(document.activeElement?.getAttribute('aria-pressed'), 'true');

  const box2El = findAll(surface, (el) => el.classList?.contains('h3csa-box') && el.dataset?.boxId === '2')[0];
  box2El.focus();
  overlayEl.dispatchEvent({
    type: 'keydown',
    key: 'Enter',
    target: box2El,
    preventDefault() {},
    stopPropagation() {},
  });
  assert.equal(document.activeElement?.dataset?.boxId, '2');
  assert.equal(document.activeElement?.getAttribute('aria-pressed'), 'true');

  // 3) Arrow nudge, Shift+Arrow resize, and PageUp/PageDown coarse resize preserve focus on recreated .h3csa-box
  const beforeNudgeX = boxes[1].keyframes[0].bbox[0];
  overlayEl.dispatchEvent({
    type: 'keydown',
    key: 'ArrowRight',
    target: document.activeElement,
    preventDefault() {},
    stopPropagation() {},
  });
  assert.ok(Math.abs(boxes[1].keyframes[0].bbox[0] - (beforeNudgeX + 0.005)) < 1e-9);
  assert.equal(document.activeElement?.classList?.contains('h3csa-box'), true);
  assert.equal(document.activeElement?.dataset?.boxId, '2');

  const beforeShiftW = boxes[1].keyframes[0].bbox[2];
  overlayEl.dispatchEvent({
    type: 'keydown',
    key: 'ArrowRight',
    shiftKey: true,
    target: document.activeElement,
    preventDefault() {},
    stopPropagation() {},
  });
  assert.ok(Math.abs(boxes[1].keyframes[0].bbox[2] - (beforeShiftW + 0.005)) < 1e-9);
  assert.equal(document.activeElement?.dataset?.boxId, '2');

  const beforePageW = boxes[1].keyframes[0].bbox[2];
  const beforePageH = boxes[1].keyframes[0].bbox[3];
  overlayEl.dispatchEvent({
    type: 'keydown',
    key: 'PageUp',
    target: document.activeElement,
    preventDefault() {},
    stopPropagation() {},
  });
  assert.ok(Math.abs(boxes[1].keyframes[0].bbox[2] - (beforePageW + 0.05)) < 1e-9);
  assert.ok(Math.abs(boxes[1].keyframes[0].bbox[3] - (beforePageH + 0.05)) < 1e-9);
  assert.equal(document.activeElement?.dataset?.boxId, '2');

  // 4) Edge handles expose role="slider", keyboard resize, and single-pointer stepper; corner handles expose role="button"
  const eHandle = findAll(surface, (el) => el.classList?.contains('h3csa-handle') && el.dataset?.handle === 'e')[0];
  assert.ok(eHandle);
  assert.equal(eHandle.getAttribute('role'), 'slider');
  assert.equal(eHandle.getAttribute('aria-orientation'), 'horizontal');
  assert.equal(eHandle.tabIndex, 0);
  eHandle.focus();
  const beforeEdgeW = boxes[1].keyframes[0].bbox[2];
  eHandle.dispatchEvent({ type: 'keydown', key: 'ArrowRight', preventDefault() {}, stopPropagation() {} });
  assert.ok(Math.abs(boxes[1].keyframes[0].bbox[2] - (beforeEdgeW + 0.005)) < 1e-9);
  assert.equal(document.activeElement?.dataset?.handle, 'e');
  assert.equal(document.activeElement?.dataset?.boxId, '2');

  // Single-pointer stepper popover opens on click and adjusts edge without dragging
  document.activeElement.click();
  const stepper = findAll(body, (el) => el.classList?.contains('h3c-handle-stepper'))[0];
  assert.ok(stepper);
  const incBtn = findAll(stepper, (el) => el.dataset?.step === 'inc')[0];
  assert.ok(incBtn);
  const beforeStepW = boxes[1].keyframes[0].bbox[2];
  incBtn.click();
  assert.ok(Math.abs(boxes[1].keyframes[0].bbox[2] - (beforeStepW + 0.005)) < 1e-9);

  // Corner handle has role="button", tabIndex=0, aria-label, and resizes on arrow keys with focus preserved
  const nwHandle = findAll(surface, (el) => el.classList?.contains('h3csa-handle') && el.dataset?.handle === 'nw')[0];
  assert.ok(nwHandle);
  assert.equal(nwHandle.getAttribute('role'), 'button');
  assert.equal(nwHandle.tabIndex, 0);
  assert.match(nwHandle.getAttribute('aria-label') ?? '', /top-left corner/i);
  nwHandle.focus();
  const beforeNwX = boxes[1].keyframes[0].bbox[0];
  nwHandle.dispatchEvent({ type: 'keydown', key: 'ArrowLeft', preventDefault() {}, stopPropagation() {} });
  assert.ok(Math.abs(boxes[1].keyframes[0].bbox[0] - (beforeNwX - 0.005)) < 1e-9);
  assert.equal(document.activeElement?.dataset?.handle, 'nw');

  // 5) Keyframe deletion restores focus when Delete keyframe button becomes disabled
  frame = 20;
  overlay.syncFrame(20);
  const activeBox = findAll(surface, (el) => el.classList?.contains('h3csa-box') && el.dataset?.boxId === '2')[0];
  activeBox.focus();
  overlayEl.dispatchEvent({ type: 'keydown', key: 'ArrowRight', target: activeBox, preventDefault() {}, stopPropagation() {} });
  assert.deepEqual(boxes[1].keyframes.map((k) => k.frame), [10, 20]);
  const delKfBtn = findAll(stage, (el) => el.dataset?.saAction === 'delete-keyframe')[0];
  delKfBtn.focus();
  delKfBtn.click();
  assert.deepEqual(boxes[1].keyframes.map((k) => k.frame), [10]);
  assert.equal(delKfBtn.disabled, true);
  assert.equal(document.activeElement?.classList?.contains('h3csa-box'), true);

  // 6) Deleting selected box falls back to remaining box, then to Add box button
  overlayEl.dispatchEvent({ type: 'keydown', key: 'Delete', target: document.activeElement, preventDefault() {}, stopPropagation() {} });
  assert.equal(boxes.length, 1);
  assert.equal(document.activeElement?.classList?.contains('h3csa-box'), true);
  assert.equal(document.activeElement?.dataset?.boxId, '1');

  overlayEl.dispatchEvent({ type: 'keydown', key: 'Delete', target: document.activeElement, preventDefault() {}, stopPropagation() {} });
  assert.equal(boxes.length, 0);
  assert.equal(document.activeElement, addBoxBtn);

  // 7) Small boxes (<56px rendered) hide mid-edge handles while keeping corners & Shift+Arrow active
  overlay.setBoxes([{
    id: 1,
    intent: 'change',
    note: 'tiny',
    keyframes: [{ frame: 20, bbox: [0.4, 0.4, 0.04, 0.04], visible: true }],
  }]);
  overlay.selectBox(1);
  const smallHandles = findAll(surface, (el) => el.classList?.contains('h3csa-handle')).map((h) => h.dataset.handle);
  assert.deepEqual(smallHandles.sort(), ['ne', 'nw', 'se', 'sw']);

  // 8) Reaching MAX_VISUAL_BOXES disables Add box button
  while (boxes.length < MAX_VISUAL_BOXES) addBoxBtn.click();
  assert.equal(boxes.length, MAX_VISUAL_BOXES);
  assert.equal(addBoxBtn.disabled, true);

  overlay.close();
});

test('test_overlay_toolbar_disabled_blur_stepper_lifecycle_vertical_keys_and_hints', async () => {
  const { body } = setupOverlayDom({ dispatchFocus: true, disabledBlur: true });
  const { StageAnnotationsOverlay } = await import('../../web/h3c_stage_annotations.mjs');
  const { closeHandleStepper } = await import('../../web/h3c_accessible_handle.mjs');
  closeHandleStepper();

  const stage = document.createElement('div');
  stage._rect = { left: 0, top: 0, width: 1000, height: 500 };
  body.append(stage);

  const video = document.createElement('video');
  video._rect = { left: 0, top: 0, width: 1000, height: 500 };
  video.videoWidth = 1000;
  video.videoHeight = 500;
  stage.append(video);

  let frame = 20;
  let boxes = [
    {
      id: 1,
      intent: 'change',
      note: 'primary',
      keyframes: [
        { frame: 10, bbox: [0.2, 0.2, 0.3, 0.4], visible: true },
        { frame: 20, bbox: [0.25, 0.25, 0.3, 0.4], visible: true },
      ],
    },
    {
      id: 2,
      intent: 'keep',
      note: 'secondary',
      keyframes: [
        { frame: 20, bbox: [0.6, 0.2, 0.2, 0.4], visible: true },
      ],
    },
  ];

  const overlay = new StageAnnotationsOverlay();
  overlay.open({
    stage,
    getVideo: () => video,
    getFrame: () => frame,
    minFrame: 0,
    maxFrame: 100,
    boxes,
    onChange: (next) => { boxes = next; },
  });

  // ensureFocusStyle() injects #h3c-focus-style
  assert.ok(document.getElementById('h3c-focus-style'));

  const surface = findAll(stage, (el) => el.classList?.contains('h3csa-surface'))[0];
  const addBoxBtn = findAll(stage, (el) => el.dataset?.saAction === 'add-box')[0];
  const delKfBtn = findAll(stage, (el) => el.dataset?.saAction === 'delete-keyframe')[0];
  const delBoxBtn = findAll(stage, (el) => el.dataset?.saAction === 'delete-box')[0];
  const clearBtn = findAll(stage, (el) => el.dataset?.saAction === 'clear-all')[0];

  // 1) Disabled-blur focus restoration: deleting keyframe disables delKfBtn -> real browser drops to body -> restored to box
  delKfBtn.focus();
  assert.ok(document.activeElement === delKfBtn);
  delKfBtn.click();
  assert.equal(delKfBtn.disabled, true);
  assert.equal(document.activeElement?.classList?.contains('h3csa-box'), true);
  assert.equal(document.activeElement?.dataset?.boxId, '1');

  // 2) Stage-specific screen-reader hints (no timeline "clip length" text) & corner Space preventDefault
  const eHandle = findAll(surface, (el) => el.dataset?.handle === 'e')[0];
  const nHandle = findAll(surface, (el) => el.dataset?.handle === 'n')[0];
  const sHandle = findAll(surface, (el) => el.dataset?.handle === 's')[0];
  const nwHandle = findAll(surface, (el) => el.dataset?.handle === 'nw')[0];
  assert.equal(eHandle.getAttribute('aria-describedby'), 'h3c-handle-hint-stage-edge-h');
  assert.equal(nHandle.getAttribute('aria-describedby'), 'h3c-handle-hint-stage-edge-v');
  assert.equal(sHandle.getAttribute('aria-describedby'), 'h3c-handle-hint-stage-edge-v');
  assert.equal(nwHandle.getAttribute('aria-describedby'), 'h3c-handle-hint-stage-corner');
  const hHint = findAll(body, (el) => el.id === 'h3c-handle-hint-stage-edge-h')[0];
  const vHint = findAll(body, (el) => el.id === 'h3c-handle-hint-stage-edge-v')[0];
  const cHint = findAll(body, (el) => el.id === 'h3c-handle-hint-stage-corner')[0];
  assert.match(hHint?.textContent ?? '', /box width/i);
  assert.doesNotMatch(hHint?.textContent ?? '', /clip length/i);
  assert.match(vHint?.textContent ?? '', /box height/i);
  assert.doesNotMatch(vHint?.textContent ?? '', /clip length/i);
  assert.match(cHint?.textContent ?? '', /box corner/i);

  let cornerSpacePrevented = false;
  nwHandle.dispatchEvent({
    type: 'keydown',
    key: ' ',
    preventDefault() { cornerSpacePrevented = true; },
    stopPropagation() {},
  });
  assert.equal(cornerSpacePrevented, true);

  // 3) Vertical n/s edge handles: ArrowUp/PageUp move UP (dy < 0), ArrowDown/PageDown move DOWN (dy > 0)
  nHandle.focus();
  const nBeforeY = boxes[0].keyframes.find((k) => k.frame === 10).bbox[1];
  document.activeElement.dispatchEvent({ type: 'keydown', key: 'ArrowUp', preventDefault() {}, stopPropagation() {} });
  const nAfterUp = boxes[0].keyframes.find((k) => k.frame === 20).bbox[1];
  assert.ok(Math.abs(nAfterUp - (nBeforeY - 0.005)) < 1e-6);

  document.activeElement.dispatchEvent({ type: 'keydown', key: 'PageUp', preventDefault() {}, stopPropagation() {} });
  const nAfterPageUp = boxes[0].keyframes.find((k) => k.frame === 20).bbox[1];
  assert.ok(Math.abs(nAfterPageUp - (nAfterUp - 0.05)) < 1e-6);

  document.activeElement.dispatchEvent({ type: 'keydown', key: 'PageDown', preventDefault() {}, stopPropagation() {} });
  const nAfterPageDown = boxes[0].keyframes.find((k) => k.frame === 20).bbox[1];
  assert.ok(Math.abs(nAfterPageDown - (nAfterPageUp + 0.05)) < 1e-6);

  document.activeElement.dispatchEvent({ type: 'keydown', key: 'ArrowDown', preventDefault() {}, stopPropagation() {} });
  const nAfterDown = boxes[0].keyframes.find((k) => k.frame === 20).bbox[1];
  assert.ok(Math.abs(nAfterDown - (nAfterPageDown + 0.005)) < 1e-6);

  const liveSHandle = findAll(surface, (el) => el.dataset?.handle === 's')[0];
  liveSHandle.focus();
  const sBeforeH = boxes[0].keyframes.find((k) => k.frame === 20).bbox[3];
  document.activeElement.dispatchEvent({ type: 'keydown', key: 'PageUp', preventDefault() {}, stopPropagation() {} });
  const sAfterPageUp = boxes[0].keyframes.find((k) => k.frame === 20).bbox[3];
  assert.ok(Math.abs(sAfterPageUp - (sBeforeH - 0.05)) < 1e-6);

  document.activeElement.dispatchEvent({ type: 'keydown', key: 'PageDown', preventDefault() {}, stopPropagation() {} });
  const sAfterPageDown = boxes[0].keyframes.find((k) => k.frame === 20).bbox[3];
  assert.ok(Math.abs(sAfterPageDown - (sAfterPageUp + 0.05)) < 1e-6);

  // 4) Escape while focus is inside .h3c-handle-stepper closes ONLY the stepper and keeps overlay open
  const stepperEl = findAll(body, (el) => el.classList?.contains('h3c-handle-stepper'))[0];
  assert.ok(stepperEl, 'focus dispatch opened stepper popover');
  const stepperDecBtn = findAll(stepperEl, (el) => el.dataset?.step === 'dec')[0];
  stepperDecBtn.focus();
  assert.ok(document.activeElement === stepperDecBtn);
  document.dispatchEvent({ type: 'keydown', key: 'Escape', preventDefault() {}, stopPropagation() {} });
  assert.equal(overlay.isOpen(), true, 'Escape inside stepper must not close the entire overlay');
  assert.equal(findAll(body, (el) => el.classList?.contains('h3c-handle-stepper')).length, 0);
  assert.equal(document.activeElement?.classList?.contains('h3csa-box'), true);
  assert.equal(document.activeElement?.dataset?.boxId, '1');

  // 5) Resize drag > 3px deadzone closes stepper and does NOT re-open it during pointermove renders
  const liveEHandle = findAll(surface, (el) => el.dataset?.handle === 'e')[0];
  liveEHandle.focus();
  assert.equal(findAll(body, (el) => el.classList?.contains('h3c-handle-stepper')).length, 1);
  const widthBeforeDrag = boxes[0].keyframes.find((k) => k.frame === 20).bbox[2];
  surface.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 11, target: liveEHandle, clientX: 500, clientY: 200 });
  // Sub-3px jitter must not initiate drag or close stepper
  surface.dispatchEvent({ type: 'pointermove', pointerId: 11, target: liveEHandle, clientX: 502, clientY: 201 });
  assert.equal(boxes[0].keyframes.find((k) => k.frame === 20).bbox[2], widthBeforeDrag);
  assert.equal(findAll(body, (el) => el.classList?.contains('h3c-handle-stepper')).length, 1);
  // > 3px drag closes stepper and keeps it closed across repeated pointermove renders
  surface.dispatchEvent({ type: 'pointermove', pointerId: 11, target: liveEHandle, clientX: 550, clientY: 200 });
  assert.equal(findAll(body, (el) => el.classList?.contains('h3c-handle-stepper')).length, 0);
  surface.dispatchEvent({ type: 'pointermove', pointerId: 11, target: liveEHandle, clientX: 580, clientY: 200 });
  assert.equal(findAll(body, (el) => el.classList?.contains('h3c-handle-stepper')).length, 0);
  surface.dispatchEvent({ type: 'pointerup', pointerId: 11, target: liveEHandle, clientX: 580, clientY: 200 });
  assert.ok(boxes[0].keyframes.find((k) => k.frame === 20).bbox[2] > widthBeforeDrag);

  // 6) Shrinking box < 56px via stepper -5 button closes stepper (no orphan) and restores focus to box
  overlay.setBoxes([
    { id: 1, intent: 'change', note: 'shrink-me', keyframes: [{ frame: 20, bbox: [0.2, 0.2, 0.08, 0.4], visible: true }] },
    { id: 2, intent: 'keep', note: 'other', keyframes: [{ frame: 20, bbox: [0.6, 0.2, 0.2, 0.4], visible: true }] },
  ]);
  overlay.selectBox(1);
  const shrinkE = findAll(surface, (el) => el.dataset?.handle === 'e')[0];
  shrinkE.focus();
  const shrinkStepper = findAll(body, (el) => el.classList?.contains('h3c-handle-stepper'))[0];
  assert.ok(shrinkStepper);
  const coarseDec = findAll(shrinkStepper, (el) => el.dataset?.step === 'coarse-dec')[0];
  coarseDec.focus();
  coarseDec.click(); // width 0.08 (80px) -> 0.03 (30px < 56px) -> edge handles removed
  assert.equal(findAll(body, (el) => el.classList?.contains('h3c-handle-stepper')).length, 0);
  assert.equal(document.activeElement?.classList?.contains('h3csa-box'), true);
  assert.equal(document.activeElement?.dataset?.boxId, '1');

  // 7) Selection change and box delete close stepper without leaving orphans; Clear all restores focus on disabled-blur
  overlay.selectBox(2);
  const box2E = findAll(surface, (el) => el.dataset?.handle === 'e')[0];
  box2E.focus();
  assert.equal(findAll(body, (el) => el.classList?.contains('h3c-handle-stepper')).length, 1);
  overlay.selectBox(1);
  assert.equal(findAll(body, (el) => el.classList?.contains('h3c-handle-stepper')).length, 0);

  clearBtn.focus();
  assert.ok(document.activeElement === clearBtn);
  clearBtn.click();
  assert.equal(clearBtn.disabled, true);
  assert.equal(delBoxBtn.disabled, true);
  assert.ok(document.activeElement === addBoxBtn, 'Clear all disabled-blur must restore focus to Add box');

  overlay.close();
});

test('test_overlay_readonly_mode_disables_mutations_and_handles', async () => {
  const { body } = setupOverlayDom({ dispatchFocus: true, disabledBlur: true });
  const { StageAnnotationsOverlay } = await import('../../web/h3c_stage_annotations.mjs');

  const stage = document.createElement('div');
  stage._rect = { left: 0, top: 0, width: 1000, height: 500 };
  body.append(stage);

  const video = document.createElement('video');
  video._rect = { left: 0, top: 0, width: 1000, height: 500 };
  video.videoWidth = 1000;
  video.videoHeight = 500;
  stage.append(video);

  let changeCalls = 0;
  const initialBoxes = [
    { id: 1, intent: 'change', note: 'first', keyframes: [{ frame: 10, bbox: [0.1, 0.1, 0.3, 0.3], visible: true }] },
    { id: 2, intent: 'keep', note: 'second', keyframes: [{ frame: 10, bbox: [0.5, 0.5, 0.3, 0.3], visible: true }] },
  ];

  const overlay = new StageAnnotationsOverlay();
  overlay.open({
    stage,
    getVideo: () => video,
    getFrame: () => 10,
    minFrame: 0,
    maxFrame: 100,
    boxes: initialBoxes,
    readOnly: true,
    onChange: () => { changeCalls += 1; },
  });

  const surface = findAll(stage, (el) => el.classList?.contains('h3csa-surface'))[0];
  const overlayEl = findAll(stage, (el) => el.classList?.contains('h3csa-overlay'))[0];
  const addBoxBtn = findAll(stage, (el) => el.dataset?.saAction === 'add-box')[0];
  const delBoxBtn = findAll(stage, (el) => el.dataset?.saAction === 'delete-box')[0];
  const clearBtn = findAll(stage, (el) => el.dataset?.saAction === 'clear-all')[0];
  const doneBtn = findAll(stage, (el) => el.dataset?.saAction === 'done')[0];
  const noteInput = findAll(stage, (el) => el.classList?.contains('h3csa-note'))[0];

  assert.equal(addBoxBtn.disabled, true);
  assert.equal(delBoxBtn.disabled, true);
  assert.equal(clearBtn.disabled, true);
  assert.equal(noteInput.disabled, true);
  assert.equal(doneBtn.disabled, false);

  // No resize handles rendered in readOnly mode
  assert.equal(findAll(surface, (el) => el.classList?.contains('h3csa-handle')).length, 0);

  // Keyboard selection via Space still works in readOnly mode
  const box2El = findAll(surface, (el) => el.classList?.contains('h3csa-box') && el.dataset?.boxId === '2')[0];
  box2El.focus();
  overlayEl.dispatchEvent({ type: 'keydown', key: ' ', target: box2El, preventDefault() {}, stopPropagation() {} });
  assert.equal(document.activeElement?.dataset?.boxId, '2');
  assert.equal(document.activeElement?.getAttribute('aria-pressed'), 'true');

  // Keyboard mutations (Arrow, Shift+Arrow, PageUp, Delete) are blocked
  for (const ev of [
    { type: 'keydown', key: 'ArrowRight', target: document.activeElement, preventDefault() {}, stopPropagation() {} },
    { type: 'keydown', key: 'ArrowRight', shiftKey: true, target: document.activeElement, preventDefault() {}, stopPropagation() {} },
    { type: 'keydown', key: 'PageUp', target: document.activeElement, preventDefault() {}, stopPropagation() {} },
    { type: 'keydown', key: 'Delete', target: document.activeElement, preventDefault() {}, stopPropagation() {} },
  ]) {
    overlayEl.dispatchEvent(ev);
  }
  assert.equal(changeCalls, 0);
  assert.equal(findAll(surface, (el) => el.classList?.contains('h3csa-box')).length, 2);

  // Escape still closes readOnly overlay
  document.dispatchEvent({ type: 'keydown', key: 'Escape', preventDefault() {}, stopPropagation() {} });
  assert.equal(overlay.isOpen(), false);
});
