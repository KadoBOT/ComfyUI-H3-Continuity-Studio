import test from 'node:test';
import assert from 'node:assert/strict';
import { buttonNamed, findAll, installDom } from './fake_dom.mjs';

function setupDomWithCanvas() {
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
  Object.defineProperty(proto, 'nextSibling', {
    configurable: true,
    get() {
      const list = this.parentNode?.childNodes;
      if (!list) return null;
      const i = list.indexOf(this);
      return i >= 0 && i + 1 < list.length ? list[i + 1] : null;
    },
  });
  proto.insertBefore ??= function insertBefore(node, ref) {
    node.parentNode?.removeChild(node);
    const idx = ref ? this.childNodes.indexOf(ref) : -1;
    if (idx < 0) this.childNodes.push(node);
    else this.childNodes.splice(idx, 0, node);
    node.parentNode = this;
    return node;
  };
  proto.getBoundingClientRect ??= () => ({ left: 0, top: 0, right: 640, bottom: 360, width: 640, height: 360 });
  proto.getClientRects ??= () => [proto.getBoundingClientRect()];
  proto.setCustomValidity ??= () => {};
  proto.checkValidity ??= () => true;
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
  proto.focus ??= function focus() { document.activeElement = this; };
  proto.blur ??= function blur() { if (document.activeElement === this) document.activeElement = null; };
  proto.matches ??= function matches(selector) {
    const tag = this.tagName?.toLowerCase() ?? '';
    return selector.split(',').some((raw) => {
      const s = raw.trim();
      if (!s) return false;
      if (s === tag) return true;
      if (s.startsWith('.') && this.classList?.contains(s.slice(1))) return true;
      return false;
    });
  };
  proto.closest ??= function closest(selector) {
    for (let cur = this; cur; cur = cur.parentNode) {
      if (cur.matches?.(selector)) return cur;
    }
    return null;
  };
  proto.querySelector ??= function querySelector(selector) {
    return this.querySelectorAll(selector)[0] ?? null;
  };
  proto.querySelectorAll ??= function querySelectorAll(selector) {
    const matchOne = (node, s) => {
      if (s.startsWith('.')) return Boolean(node.classList?.contains(s.slice(1)));
      if (s.startsWith('[') && s.endsWith(']')) {
        const inner = s.slice(1, -1);
        const eq = inner.indexOf('=');
        if (eq < 0) return node.getAttribute?.(inner) != null;
        const k = inner.slice(0, eq).trim();
        const v = inner.slice(eq + 1).trim().replace(/^["']|["']$/g, '');
        return node.getAttribute?.(k) === v;
      }
      return node.tagName?.toLowerCase() === s.toLowerCase();
    };
    const parts = selector.split(',').map((p) => p.trim()).filter(Boolean);
    return findAll(this, (node) => node !== this && parts.some((p) => matchOne(node, p)));
  };
  proto.setPointerCapture ??= () => {};
  proto.releasePointerCapture ??= () => {};
  proto.click = function click() {
    if (!this.disabled) {
      this.dispatchEvent({ type: 'click', target: this, bubbles: true, button: 0, preventDefault() {}, stopPropagation() {} });
    }
  };
  const patchStyle = (node) => {
    node.style.setProperty = function setProperty(k, v) { this[k] = v; };
    node.style.removeProperty = function removeProperty(k) { delete this[k]; };
    return node;
  };
  patchStyle(body);
  patchStyle(docEl);
  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => {
    const node = patchStyle(origCreate(tag));
    if (String(tag).toLowerCase() === 'canvas') {
      node.width = 640;
      node.height = 360;
      const ops = [];
      node._ops = ops;
      const ctx = {
        fillStyle: '#000',
        strokeStyle: '#fff',
        lineWidth: 1,
        lineCap: 'round',
        lineJoin: 'round',
        globalCompositeOperation: 'source-over',
        save() { ops.push(['save']); },
        restore() { ops.push(['restore']); },
        translate(...a) { ops.push(['translate', ...a]); },
        rotate(...a) { ops.push(['rotate', ...a]); },
        scale(...a) { ops.push(['scale', ...a]); },
        clearRect(...a) { ops.push(['clearRect', ...a]); },
        fillRect(...a) { ops.push(['fillRect', ...a]); },
        strokeRect(...a) { ops.push(['strokeRect', ...a]); },
        beginPath() { ops.push(['beginPath']); },
        moveTo(...a) { ops.push(['moveTo', ...a]); },
        lineTo(...a) { ops.push(['lineTo', ...a]); },
        arc(...a) { ops.push(['arc', ...a]); },
        fill() { ops.push(['fill']); },
        stroke() { ops.push(['stroke']); },
        setLineDash(...a) { ops.push(['setLineDash', ...a]); },
        drawImage(...a) { ops.push(['drawImage', ...a]); },
        getImageData(x, y, w, h) {
          return { data: new Uint8ClampedArray(Math.max(1, w * h * 4)) };
        },
        putImageData() {},
      };
      node.getContext = () => ctx;
      node.toBlob = (cb) => cb(new Blob([new Uint8Array([137, 80, 78, 71])], { type: 'image/png' }));
    }
    return node;
  };
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  globalThis.window = globalThis;
  globalThis.addEventListener ??= () => {};
  globalThis.removeEventListener ??= () => {};
  globalThis.Image = class FakeImage {
    set src(v) {
      this._src = v;
      if (typeof this.onload === 'function') this.onload();
    }
    get src() { return this._src; }
  };
}

test('h3c_timeline_model normalizes spatial_mask on visual patches and clears it on audio_patch/take', async () => {
  const { parseState, MAX_MASK_FEATHER_PX } = await import('../../web/h3c_timeline_model.mjs');

  const state = parseState(JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [{
      id: 'b1',
      frames: 100,
      patches: [
        {
          id: 'p1',
          kind: 'ai_chunk',
          in_frame: 10,
          out_frame: 40,
          spatial_mask: {
            file: { filename: 'mask_abc.png', subfolder: 'h3_previews', type: 'output' },
            feather_px: 20,
            invert: true,
            bbox: [0.1, 0.2, 0.4, 0.5],
          },
        },
        {
          id: 'p2',
          kind: 'keyframe_chunk',
          in_frame: 40,
          out_frame: 70,
          spatial_mask: {
            file: { filename: 'mask_kf.png', subfolder: 'h3_previews', type: 'output' },
            feather_px: MAX_MASK_FEATHER_PX + 50,
            invert: false,
          },
        },
        {
          id: 'p3',
          kind: 'ai_chunk',
          in_frame: 70,
          out_frame: 85,
          spatial_mask: {
            file: { filename: '../evil.png', subfolder: 'h3_previews', type: 'output' },
            feather_px: 8,
          },
        },
        {
          id: 'p4',
          kind: 'audio_patch',
          in_frame: 0,
          out_frame: 10,
          audio_mode: 'mute',
          spatial_mask: {
            file: { filename: 'mask_abc.png', subfolder: 'h3_previews', type: 'output' },
            feather_px: 8,
          },
        },
        {
          id: 'p5',
          kind: 'take',
          in_frame: 85,
          out_frame: 100,
          source_take: '2026-12-01T00:00:00',
          spatial_mask: {
            file: { filename: 'mask_abc.png', subfolder: 'h3_previews', type: 'output' },
            feather_px: 8,
          },
        },
      ],
    }],
  }));

  const byId = Object.fromEntries(state.boxes[0].patches.map((p) => [p.id, p]));
  assert.deepEqual(byId.p1.spatial_mask, {
    file: { filename: 'mask_abc.png', subfolder: 'h3_previews', type: 'output' },
    feather_px: 20,
    invert: true,
    bbox: [0.1, 0.2, 0.4, 0.5],
  });
  assert.equal(byId.p2.spatial_mask.feather_px, MAX_MASK_FEATHER_PX);
  assert.equal(byId.p3.spatial_mask, null);
  assert.equal(byId.p4.spatial_mask, null);
  assert.equal(byId.p5.spatial_mask, null);
});

test('flattenEligibilityOf requires gpu when active visual patch has spatial_mask', async () => {
  setupDomWithCanvas();
  const { TimelineEditor } = await import('../../web/h3c_timeline_editor.mjs');
  const mask = { file: { filename: 'mask_1.png', subfolder: 'h3_previews', type: 'output' }, feather_px: 12, invert: false };
  const check = (box) => TimelineEditor.prototype.flattenEligibilityOf.call({
    state: { boxes: [box] },
    selected: 0,
    status: {},
    statusOf: () => ({}),
    patchStatusOf: () => ({}),
    isPatchStale: () => false,
  }, 0);

  const instant = check({
    id: 'b1',
    frames: 60,
    patches: [{ id: 'p1', kind: 'ai_chunk', in_frame: 0, out_frame: 60 }],
  });
  assert.equal(instant.mode, 'instant');

  const gpu = check({
    id: 'b1',
    frames: 60,
    patches: [{ id: 'p1', kind: 'ai_chunk', in_frame: 0, out_frame: 60, spatial_mask: mask }],
  });
  assert.equal(gpu.mode, 'gpu');

  const bypassed = check({
    id: 'b1',
    frames: 60,
    patches: [{ id: 'p1', kind: 'ai_chunk', in_frame: 0, out_frame: 60, bypass: true, spatial_mask: mask }],
  });
  assert.equal(bypassed.mode, 'instant');
});

test('PatchInspector Stage mask editor mounts on studio.stage, paints, uploads, updates feather/invert, and tears down', async () => {
  setupDomWithCanvas();
  const { PatchInspector } = await import('../../web/h3c_patch_inspector.mjs');

  const stageEl = document.createElement('div');
  stageEl.classList.add('h3c-stage');
  document.body.append(stageEl);

  const patch = {
    id: 'p_ai',
    kind: 'ai_chunk',
    in_frame: 10,
    out_frame: 40,
    prompt: 'Fix logo',
    audio_mode: 'keep_original',
    bypass: false,
  };
  const clip = { id: 'b1', frames: 90, patches: [patch] };
  const state = { version: 1, prompt: '', boxes: [clip], settings: { width: 640, height: 360 } };

  let committed = 0;
  const editor = {
    state,
    status: {},
    host: {
      viewUrl: (file) => `/view?filename=${file.filename}`,
      connected: () => true,
      context: () => 39,
      runningBox: () => null,
    },
    commit: () => { committed += 1; },
    sync: () => {},
    _isPatchStale: () => false,
  };
  const studio = {
    stage: stageEl,
    editor,
    refresh: () => {},
  };

  const uploads = [];
  const origFetch = globalThis.fetch;
  globalThis.fetch = async (url, opts) => {
    uploads.push({ url, opts });
    return {
      ok: true,
      json: async () => ({
        ok: true,
        file: { filename: 'mask_uploaded.png', subfolder: 'h3_previews', type: 'output' },
      }),
    };
  };

  try {
    const inspector = new PatchInspector({ editor, studio });
    document.body.append(inspector.root);
    inspector.show('b1', 'p_ai');

    // Spatial mask section visible for ai_chunk
    assert.equal(inspector.maskCardEl.hidden, false);

    // Open Stage mask editor -> mounts overlay inside studio.stage
    inspector.maskToggleBtn.click();
    assert.equal(inspector._maskOverlayEl.parentNode, stageEl);

    // Paint with brush
    inspector._maskCanvasEl.dispatchEvent({
      type: 'pointerdown',
      clientX: 100,
      clientY: 100,
      pointerId: 1,
      button: 0,
      preventDefault() {},
    });
    inspector._maskCanvasEl.dispatchEvent({
      type: 'pointermove',
      clientX: 160,
      clientY: 140,
      pointerId: 1,
      preventDefault() {},
    });
    inspector._maskCanvasEl.dispatchEvent({
      type: 'pointerup',
      clientX: 160,
      clientY: 140,
      pointerId: 1,
      preventDefault() {},
    });

    // Save mask -> POST /h3c/patches/mask-upload
    await inspector.saveSpatialMask();
    assert.equal(uploads.length, 1);
    assert.equal(uploads[0].url, '/h3c/patches/mask-upload');
    assert.equal(clip.patches[0].spatial_mask.file.filename, 'mask_uploaded.png');
    assert.ok(committed >= 1);

    // Feather and invert controls mutate spatial_mask
    inspector.maskFeatherInput.value = '24';
    inspector.maskFeatherInput.dispatchEvent({ type: 'change', target: inspector.maskFeatherInput });
    assert.equal(clip.patches[0].spatial_mask.feather_px, 24);

    inspector.maskInvertInput.checked = true;
    inspector.maskInvertInput.dispatchEvent({ type: 'change', target: inspector.maskInvertInput });
    assert.equal(clip.patches[0].spatial_mask.invert, true);

    // Clear mask removes spatial_mask
    inspector.maskClearBtn.click();
    assert.equal(clip.patches[0].spatial_mask, null);

    // Switching to an audio_patch hides spatial mask card and unmounts Stage overlay
    clip.patches.push({ id: 'p_aud', kind: 'audio_patch', in_frame: 0, out_frame: 10, audio_mode: 'mute' });
    inspector.show('b1', 'p_aud');
    assert.equal(inspector.maskCardEl.hidden, true);
    assert.notEqual(inspector._maskOverlayEl.parentNode, stageEl);
  } finally {
    globalThis.fetch = origFetch;
  }
});

test('PatchInspector resets per-patch mask strokes, dirty flag, base image, and default feather/invert when switching targets', async () => {
  setupDomWithCanvas();
  const { PatchInspector } = await import('../../web/h3c_patch_inspector.mjs');

  const stageEl = document.createElement('div');
  stageEl.classList.add('h3c-stage');
  document.body.append(stageEl);

  const patchA = {
    id: 'p_a',
    kind: 'ai_chunk',
    in_frame: 0,
    out_frame: 30,
    prompt: 'Fix A',
    audio_mode: 'keep_original',
    bypass: false,
  };
  const patchB = {
    id: 'p_b',
    kind: 'ai_chunk',
    in_frame: 30,
    out_frame: 60,
    prompt: 'Fix B',
    audio_mode: 'keep_original',
    bypass: false,
  };
  const clip = { id: 'b1', frames: 90, patches: [patchA, patchB] };
  const state = { version: 1, prompt: '', boxes: [clip], settings: { width: 640, height: 360 } };

  const editor = {
    state,
    status: {},
    host: {
      viewUrl: (file) => `/view?filename=${file.filename}`,
      connected: () => true,
      context: () => 39,
      runningBox: () => null,
    },
    commit: () => {},
    sync: () => {},
    _isPatchStale: () => false,
  };
  const studio = { stage: stageEl, editor, refresh: () => {} };

  const origFetch = globalThis.fetch;
  let uploadCount = 0;
  globalThis.fetch = async () => {
    uploadCount += 1;
    return {
      ok: true,
      json: async () => ({
        ok: true,
        file: { filename: `mask_${uploadCount}.png`, subfolder: 'h3_previews', type: 'output' },
      }),
    };
  };

  try {
    const inspector = new PatchInspector({ editor, studio });
    document.body.append(inspector.root);

    // Paint strokes and customize feather/invert on Patch A
    inspector.show('b1', 'p_a');
    inspector.openMaskEditor();
    inspector.maskFeatherInput.value = '36';
    inspector.maskFeatherInput.dispatchEvent({ type: 'change', target: inspector.maskFeatherInput });
    inspector.maskInvertInput.checked = true;
    inspector.maskInvertInput.dispatchEvent({ type: 'change', target: inspector.maskInvertInput });

    inspector._maskCanvasEl.dispatchEvent({
      type: 'pointerdown', clientX: 64, clientY: 36, pointerId: 1, button: 0, preventDefault() {},
    });
    inspector._maskCanvasEl.dispatchEvent({
      type: 'pointermove', clientX: 192, clientY: 144, pointerId: 1, preventDefault() {},
    });
    inspector._maskCanvasEl.dispatchEvent({
      type: 'pointerup', clientX: 192, clientY: 144, pointerId: 1, preventDefault() {},
    });
    assert.equal(inspector._maskStrokes.length, 1);
    assert.equal(inspector._maskDirty, true);
    assert.equal(inspector._maskFeatherPx, 36);
    assert.equal(inspector._maskInvert, true);

    // Switching while dirty must prompt via the inline confirmation strip instead of wiping silently
    const switchedImmediately = inspector.show('b1', 'p_b');
    assert.equal(switchedImmediately, false);
    assert.equal(inspector.target.patchId, 'p_a');
    assert.equal(inspector._maskOpen, true);
    assert.equal(inspector._maskConfirmEl.hidden, false);
    assert.equal(inspector._maskStrokes.length, 1);

    // Discarding completes the switch to unmasked Patch B -> all per-patch mask state resets to defaults
    inspector._confirmMaskDiscardAndClose();
    assert.equal(inspector.target.patchId, 'p_b');
    assert.equal(inspector._maskOpen, false);
    assert.equal(inspector._maskStrokes.length, 0);
    assert.equal(inspector._maskDirty, false);
    assert.equal(inspector._maskBaseImage, null);
    assert.equal(inspector._maskBaseBbox, null);
    assert.equal(inspector._maskFeatherPx, 12);
    assert.equal(inspector._maskInvert, false);
    assert.equal(inspector.maskFeatherInput.value, '12');
    assert.equal(inspector.maskInvertInput.checked, false);

    // Opening and saving on Patch B must not carry over Patch A's strokes, feather, or invert
    inspector.openMaskEditor();
    inspector._maskCanvasEl._ops.length = 0;
    inspector._redrawMaskCanvas();
    assert.equal(inspector._maskCanvasEl._ops.some(([op]) => op === 'drawImage' || op === 'stroke' || op === 'arc'), false);

    await inspector.saveSpatialMask();
    assert.equal(clip.patches[1].spatial_mask.feather_px, 12);
    assert.equal(clip.patches[1].spatial_mask.invert, false);
    assert.equal(clip.patches[1].spatial_mask.bbox, undefined);
  } finally {
    globalThis.fetch = origFetch;
  }
});

test('PatchInspector loads existing spatial_mask.file as base canvas layer, preserves/recomputes bbox, cancels stale loads, and resets on clear', async () => {
  setupDomWithCanvas();
  const { PatchInspector } = await import('../../web/h3c_patch_inspector.mjs');

  const stageEl = document.createElement('div');
  stageEl.classList.add('h3c-stage');
  document.body.append(stageEl);

  const patchA = {
    id: 'p_a',
    kind: 'ai_chunk',
    in_frame: 0,
    out_frame: 30,
    prompt: 'Fix A',
    audio_mode: 'keep_original',
    bypass: false,
    spatial_mask: {
      file: { filename: 'mask_existing.png', subfolder: 'h3_previews', type: 'output' },
      feather_px: 18,
      invert: true,
      bbox: [0.1, 0.2, 0.3, 0.4],
    },
  };
  const patchB = {
    id: 'p_b',
    kind: 'ai_chunk',
    in_frame: 30,
    out_frame: 60,
    prompt: 'Fix B',
    audio_mode: 'keep_original',
    bypass: false,
  };
  const clip = { id: 'b1', frames: 90, patches: [patchA, patchB] };
  const state = { version: 1, prompt: '', boxes: [clip], settings: { width: 640, height: 360 } };

  const editor = {
    state,
    status: {},
    host: {
      viewUrl: (file) => `/view?filename=${file.filename}`,
      connected: () => true,
      context: () => 39,
      runningBox: () => null,
    },
    commit: () => {},
    sync: () => {},
    _isPatchStale: () => false,
  };
  const studio = { stage: stageEl, editor, refresh: () => {} };

  const origFetch = globalThis.fetch;
  const origImage = globalThis.Image;
  let uploadCount = 0;
  globalThis.fetch = async () => {
    uploadCount += 1;
    return {
      ok: true,
      json: async () => ({
        ok: true,
        file: { filename: `mask_saved_${uploadCount}.png`, subfolder: 'h3_previews', type: 'output' },
      }),
    };
  };

  try {
    const inspector = new PatchInspector({ editor, studio });
    document.body.append(inspector.root);
    inspector.show('b1', 'p_a');

    // 1. Re-opening mask editor on an already-masked patch loads existing.file as base canvas layer
    inspector.openMaskEditor();
    assert.ok(inspector._maskBaseImage);
    assert.equal(inspector._maskBaseImage.src, '/view?filename=mask_existing.png');
    const drawIdx = inspector._maskCanvasEl._ops.findIndex(([op]) => op === 'drawImage');
    assert.ok(drawIdx >= 0, 'existing mask base image should be drawn onto canvas');

    // 2. Painting an eraser stroke draws base layer first, then eraser stroke on top
    inspector.setMaskTool('eraser');
    inspector._maskCanvasEl._ops.length = 0;
    inspector._maskCanvasEl.dispatchEvent({
      type: 'pointerdown', clientX: 120, clientY: 120, pointerId: 2, button: 0, preventDefault() {},
    });
    inspector._maskCanvasEl.dispatchEvent({
      type: 'pointerup', clientX: 120, clientY: 120, pointerId: 2, preventDefault() {},
    });
    const baseDrawPos = inspector._maskCanvasEl._ops.findIndex(([op]) => op === 'drawImage');
    const eraserArcPos = inspector._maskCanvasEl._ops.findIndex(([op]) => op === 'arc');
    assert.ok(baseDrawPos >= 0 && eraserArcPos > baseDrawPos, 'base image must be drawn under subsequent strokes');

    // 3. Saving without adding brush/rect strokes preserves existing bbox when canvas getImageData has no rasterized pixels
    await inspector.saveSpatialMask();
    assert.deepEqual(clip.patches[0].spatial_mask.bbox, [0.1, 0.2, 0.3, 0.4]);
    assert.equal(clip.patches[0].spatial_mask.feather_px, 18);
    assert.equal(clip.patches[0].spatial_mask.invert, true);

    // 4. Adding a rectangle stroke unions with existing bbox
    inspector.setMaskTool('rect');
    inspector._maskCanvasEl.dispatchEvent({
      type: 'pointerdown', clientX: 320, clientY: 180, pointerId: 3, button: 0, preventDefault() {},
    });
    inspector._maskCanvasEl.dispatchEvent({
      type: 'pointerup', clientX: 512, clientY: 288, pointerId: 3, preventDefault() {},
    });
    await inspector.saveSpatialMask();
    assert.deepEqual(clip.patches[0].spatial_mask.bbox, [0.1, 0.2, 0.7, 0.6]);

    // 5. When canvas getImageData exposes non-zero luma pixels, _computeMaskBbox recomputes from canvas pixels
    const canvas = inspector._maskCanvasEl;
    const ctx2d = canvas.getContext('2d');
    const origGetImageData = ctx2d.getImageData;
    ctx2d.getImageData = (x, y, w, h) => {
      const data = new Uint8ClampedArray(w * h * 4);
      // Light up a 64x36 region starting at (160, 90) -> [0.25, 0.25, 0.1, 0.1]
      for (let py = 90; py < 126; py += 1) {
        for (let px = 160; px < 224; px += 1) {
          const i = (py * w + px) * 4;
          data[i] = 255;
          data[i + 1] = 255;
          data[i + 2] = 255;
          data[i + 3] = 255;
        }
      }
      return { data };
    };
    try {
      assert.deepEqual(inspector._computeMaskBbox(), [0.25, 0.25, 0.1, 0.1]);
    } finally {
      ctx2d.getImageData = origGetImageData;
    }

    // 6. clearSpatialMask resets base layer and bbox
    inspector._maskCanvasEl._ops.length = 0;
    inspector.clearSpatialMask({ commit: false });
    assert.equal(inspector._maskBaseImage, null);
    assert.equal(inspector._maskBaseBbox, null);
    assert.equal(inspector._computeMaskBbox(), null);
    assert.equal(inspector._maskCanvasEl._ops.some(([op]) => op === 'drawImage'), false);

    // 7. Ticket cancellation: stale async Image load finishing after close/switch must be ignored
    const pendingImages = [];
    globalThis.Image = class DeferredImage {
      set src(v) {
        this._src = v;
        pendingImages.push(this);
      }
      get src() { return this._src; }
    };
    inspector.closeMaskEditor({ force: true });
    inspector.openMaskEditor();
    assert.equal(pendingImages.length, 1);
    const staleImg = pendingImages[0];

    // Switch to Patch B before Patch A's mask image finishes loading
    inspector.show('b1', 'p_b');
    inspector.openMaskEditor();
    inspector._maskCanvasEl._ops.length = 0;
    staleImg.onload?.();
    assert.equal(inspector._maskBaseImage, null);
    assert.equal(inspector._maskCanvasEl._ops.some(([op]) => op === 'drawImage'), false);
  } finally {
    globalThis.fetch = origFetch;
    globalThis.Image = origImage;
  }
});

test('normalizeSpatialMask validates sorted keyframes, dilation_px, and rejects invalid bounds or transforms', async () => {
  const { normalizeSpatialMask, resolveSpatialMaskAtFrame, MAX_MASK_DILATION_PX } = await import('../../web/h3c_timeline_model.mjs');
  const baseFile = { filename: 'mask_base.png', subfolder: 'h3_previews', type: 'output' };
  const overrideFile = { filename: 'mask_mid.png', subfolder: 'h3_previews', type: 'output' };

  const normalized = normalizeSpatialMask({
    file: baseFile,
    feather_px: 12,
    dilation_px: 8,
    invert: false,
    keyframes: [
      { frame: 30, tx: 20, ty: -10, sx: 1.5, sy: 0.75, rot_deg: 15 },
      { frame: 10, tx: 0, ty: 0, file: overrideFile },
    ],
  }, { id: 'p1', strict: true, inFrame: 10, outFrame: 40 });

  assert.equal(normalized.dilation_px, 8);
  assert.deepEqual(normalized.keyframes, [
    { frame: 10, tx: 0, ty: 0, sx: 1, sy: 1, rot_deg: 0, file: overrideFile },
    { frame: 30, tx: 20, ty: -10, sx: 1.5, sy: 0.75, rot_deg: 15 },
  ]);

  // Interpolation at midpoint frame 20
  const mid = resolveSpatialMaskAtFrame(normalized, 20);
  assert.deepEqual(mid.file, overrideFile);
  assert.deepEqual(mid.keyframes, [{ frame: 20, tx: 10, ty: -5, sx: 1.25, sy: 0.875, rot_deg: 7.5 }]);

  // Strict errors on invalid frame bounds, duplicate frames, non-numeric transforms, non-positive scale, bad dilation
  const invalidCases = [
    { file: baseFile, dilation_px: -1 },
    { file: baseFile, dilation_px: MAX_MASK_DILATION_PX + 1 },
    { file: baseFile, dilation_px: true },
    { file: baseFile, keyframes: 'bad' },
    { file: baseFile, keyframes: [{ frame: 5, tx: 0 }] }, // below inFrame=10
    { file: baseFile, keyframes: [{ frame: 40, tx: 0 }] }, // >= outFrame=40
    { file: baseFile, keyframes: [{ frame: 10.5, tx: 0 }] },
    { file: baseFile, keyframes: [{ frame: 10 }, { frame: 10 }] }, // duplicate
    { file: baseFile, keyframes: [{ frame: 10, tx: 'nope' }] },
    { file: baseFile, keyframes: [{ frame: 10, sx: 0 }] },
    { file: baseFile, keyframes: [{ frame: 10, sy: -1 }] },
    { file: baseFile, keyframes: [{ frame: 10, rot_deg: NaN }] },
    { file: baseFile, keyframes: [{ frame: 10, file: { filename: '../evil.png', subfolder: 'h3_previews', type: 'output' } }] },
  ];
  for (const bad of invalidCases) {
    assert.throws(() => normalizeSpatialMask(bad, { id: 'p1', strict: true, inFrame: 10, outFrame: 40 }));
  }
});

test('PatchInspector.fixStillFrame forwards resolved frame k spatial_mask inside target.spatial_mask', async () => {
  setupDomWithCanvas();
  const { PatchInspector } = await import('../../web/h3c_patch_inspector.mjs');

  const baseFile = { filename: 'mask_base.png', subfolder: 'h3_previews', type: 'output' };
  const extractedFile = { filename: 'frame_20.png', subfolder: 'h3_previews', type: 'output' };
  const fixedFile = { filename: 'still_fixed.png', subfolder: 'h3_previews', type: 'output' };
  const requests = [];

  const clip = {
    id: 'b1',
    frames: 60,
    prompt: 'base prompt',
    patches: [
      {
        id: 'p_masked',
        kind: 'keyframe_chunk',
        in_frame: 10,
        out_frame: 40,
        guide_frame: 20,
        keyframe_guides: [{ frame: 20, image: null, retouch_prompt: 'fix sign' }],
        prompt: 'patch prompt',
        seed: 123,
        spatial_mask: {
          file: baseFile,
          feather_px: 10,
          dilation_px: 6,
          invert: false,
          keyframes: [
            { frame: 10, tx: 0, ty: 0, sx: 1, sy: 1, rot_deg: 0 },
            { frame: 30, tx: 20, ty: -10, sx: 1.4, sy: 1.2, rot_deg: 10 },
          ],
        },
      },
      {
        id: 'p_unmasked',
        kind: 'keyframe_chunk',
        in_frame: 10,
        out_frame: 40,
        guide_frame: 20,
        keyframe_guides: [{ frame: 20, image: null, retouch_prompt: 'fix all' }],
        prompt: 'patch prompt',
        seed: 456,
        spatial_mask: null,
      },
    ],
  };

  const editor = {
    state: { boxes: [clip], settings: {} },
    host: {
      stillReceipts: () => [],
      viewUrl: (file) => `/view?filename=${file.filename}`,
      connected: () => true,
      context: () => 39,
      runningBox: () => null,
      generateStill: async (req) => {
        requests.push(req);
        return { state: 'complete', prompt_id: 'pid-1', images: [{ file: fixedFile }] };
      },
    },
    readOnly: false,
    commit: () => {},
    sync: () => {},
    _isPatchStale: () => false,
    render: () => {},
  };
  const studio = { stage: document.createElement('div'), editor, refresh: () => {} };

  const inspector = new PatchInspector({ editor, studio });
  inspector._extractFrame = async () => ({ file: extractedFile });

  // 1. Masked keyframe_chunk forwards resolved frame 20 spatial_mask
  inspector.show('b1', 'p_masked');
  await inspector.fixStillFrame();
  assert.equal(requests.length, 1);
  assert.equal(requests[0].target.kind, 'patch_frame');
  assert.equal(requests[0].target.frame, 20);
  assert.deepEqual(requests[0].target.source_file, extractedFile);
  assert.deepEqual(requests[0].target.spatial_mask, {
    file: baseFile,
    feather_px: 10,
    dilation_px: 6,
    invert: false,
    keyframes: [{ frame: 20, tx: 10, ty: -5, sx: 1.2, sy: 1.1, rot_deg: 5 }],
  });

  // 2. Unmasked keyframe_chunk omits target.spatial_mask
  inspector.show('b1', 'p_unmasked');
  await inspector.fixStillFrame();
  assert.equal(requests.length, 2);
  assert.equal('spatial_mask' in requests[1].target, false);
});

test('splitClipAt (rendered & unrendered) and promotePatchToClip rebase spatial_mask.keyframes with visual continuity', async () => {
  const {
    normalizeSpatialMask,
    resolveSpatialMaskAtFrame,
    splitClipAt,
    promotePatchToClip,
  } = await import('../../web/h3c_timeline_model.mjs');

  const baseFile = { filename: 'mask_base.png', subfolder: 'h3_previews', type: 'output' };
  const overrideA = { filename: 'mask_a.png', subfolder: 'h3_previews', type: 'output' };
  const origMask = {
    file: baseFile,
    feather_px: 8,
    dilation_px: 4,
    invert: false,
    keyframes: [
      { frame: 10, tx: 0, ty: 0, sx: 1, sy: 1, rot_deg: 0, file: overrideA },
      { frame: 30, tx: 20, ty: -10, sx: 1.4, sy: 0.8, rot_deg: 20 },
    ],
  };

  // 1. Rendered clip split across a straddling keyframed-mask patch
  const renderedState = {
    version: 1,
    boxes: [{
      id: 'b1',
      frames: 60,
      source_take: 'take-base',
      patches: [{
        id: 'p1',
        kind: 'ai_chunk',
        in_frame: 10,
        out_frame: 40,
        prompt: 'masked edit',
        seed: 42,
        spatial_mask: structuredClone(origMask),
      }],
    }],
  };
  splitClipAt(renderedState, 0, 20, 'take-base');
  const leftPatch = renderedState.boxes[0].patches[0];
  const rightPatch = renderedState.boxes[1].patches[0];
  assert.equal(leftPatch.in_frame, 10);
  assert.equal(leftPatch.out_frame, 20);
  assert.equal(rightPatch.in_frame, 20);
  assert.equal(rightPatch.out_frame, 40);

  // Strict JS validation passes on both halves
  const normLeft = normalizeSpatialMask(leftPatch.spatial_mask, {
    id: leftPatch.id, strict: true, inFrame: leftPatch.in_frame, outFrame: leftPatch.out_frame,
  });
  const normRight = normalizeSpatialMask(rightPatch.spatial_mask, {
    id: rightPatch.id, strict: true, inFrame: rightPatch.in_frame, outFrame: rightPatch.out_frame,
  });
  assert.deepEqual(normLeft.keyframes.map((k) => k.frame), [10, 19]);
  assert.deepEqual(normRight.keyframes.map((k) => k.frame), [20, 30]);
  assert.deepEqual(normRight.keyframes[0].file, overrideA);

  // Visual continuity holds at every integer frame on both halves
  for (let f = 10; f < 20; f++) {
    const expected = resolveSpatialMaskAtFrame(origMask, f);
    const actual = resolveSpatialMaskAtFrame(normLeft, f);
    assert.deepEqual(actual.file, expected.file, `left file mismatch at frame ${f}`);
    for (const k of ['tx', 'ty', 'sx', 'sy', 'rot_deg']) {
      assert.ok(Math.abs(actual.keyframes[0][k] - expected.keyframes[0][k]) < 1e-9, `left ${k} mismatch at frame ${f}`);
    }
  }
  for (let f = 20; f < 40; f++) {
    const expected = resolveSpatialMaskAtFrame(origMask, f);
    const actual = resolveSpatialMaskAtFrame(normRight, f);
    assert.deepEqual(actual.file, expected.file, `right file mismatch at frame ${f}`);
    for (const k of ['tx', 'ty', 'sx', 'sy', 'rot_deg']) {
      assert.ok(Math.abs(actual.keyframes[0][k] - expected.keyframes[0][k]) < 1e-9, `right ${k} mismatch at frame ${f}`);
    }
  }

  // 2. Unrendered clip split rebases AND shifts keyframe coordinates
  const unrenderedState = {
    version: 1,
    boxes: [{
      id: 'b1',
      frames: 60,
      patches: [{
        id: 'p1',
        kind: 'ai_chunk',
        in_frame: 10,
        out_frame: 40,
        prompt: 'unrendered masked edit',
        seed: 99,
        spatial_mask: structuredClone(origMask),
      }],
    }],
  };
  splitClipAt(unrenderedState, 0, 20);
  const uLeft = unrenderedState.boxes[0].patches[0];
  const uRight = unrenderedState.boxes[1].patches[0];
  assert.equal(uLeft.in_frame, 10);
  assert.equal(uLeft.out_frame, 20);
  assert.equal(uRight.in_frame, 0);
  assert.equal(uRight.out_frame, 20);
  const normULeft = normalizeSpatialMask(uLeft.spatial_mask, {
    id: uLeft.id, strict: true, inFrame: uLeft.in_frame, outFrame: uLeft.out_frame,
  });
  const normURight = normalizeSpatialMask(uRight.spatial_mask, {
    id: uRight.id, strict: true, inFrame: uRight.in_frame, outFrame: uRight.out_frame,
  });
  assert.deepEqual(normULeft.keyframes.map((k) => k.frame), [10, 19]);
  assert.deepEqual(normURight.keyframes.map((k) => k.frame), [0, 10]);
  assert.deepEqual(normURight.keyframes[0].file, overrideA);
  for (let f = 20; f < 40; f++) {
    const expected = resolveSpatialMaskAtFrame(origMask, f);
    const actual = resolveSpatialMaskAtFrame(normURight, f - 20);
    assert.deepEqual(actual.file, expected.file, `unrendered right file mismatch at frame ${f}`);
    for (const k of ['tx', 'ty', 'sx', 'sy', 'rot_deg']) {
      assert.ok(Math.abs(actual.keyframes[0][k] - expected.keyframes[0][k]) < 1e-9, `unrendered right ${k} mismatch at frame ${f}`);
    }
  }

  // 3. promotePatchToClip splits an adjacent straddling keyframed-mask patch cleanly
  const promoState = {
    version: 1,
    boxes: [{
      id: 'b1',
      frames: 60,
      source_take: 'take-base',
      patches: [
        { id: 'p_promo', kind: 'ai_chunk', in_frame: 20, out_frame: 30, prompt: 'promo', seed: 1 },
        { id: 'p_other', kind: 'ai_chunk', in_frame: 10, out_frame: 40, bypass: true, prompt: 'other', seed: 2, spatial_mask: structuredClone(origMask) },
      ],
    }],
  };
  promotePatchToClip(promoState, 0, 'p_promo', 'take-base', 'take-promo');
  const beforePatch = promoState.boxes[0].patches[0];
  const afterPatch = promoState.boxes[2].patches[0];
  normalizeSpatialMask(beforePatch.spatial_mask, {
    id: beforePatch.id, strict: true, inFrame: beforePatch.in_frame, outFrame: beforePatch.out_frame,
  });
  normalizeSpatialMask(afterPatch.spatial_mask, {
    id: afterPatch.id, strict: true, inFrame: afterPatch.in_frame, outFrame: afterPatch.out_frame,
  });
  assert.deepEqual(beforePatch.spatial_mask.keyframes.map((k) => k.frame), [10, 19]);
  assert.deepEqual(afterPatch.spatial_mask.keyframes.map((k) => k.frame), [30]);
});

test('updatePatch rebases spatial_mask.keyframes on span trims and preserves strict validation on explicit spatial_mask', async () => {
  const {
    normalizeSpatialMask,
    resolveSpatialMaskAtFrame,
    updatePatch,
  } = await import('../../web/h3c_timeline_model.mjs');

  const baseFile = { filename: 'mask_base.png', subfolder: 'h3_previews', type: 'output' };
  const overrideA = { filename: 'mask_a.png', subfolder: 'h3_previews', type: 'output' };
  const origMask = {
    file: baseFile,
    feather_px: 6,
    invert: false,
    keyframes: [
      { frame: 10, tx: 0, ty: 0, sx: 1, sy: 1, rot_deg: 0, file: overrideA },
      { frame: 30, tx: 20, ty: 10, sx: 1.2, sy: 0.8, rot_deg: 10 },
    ],
  };

  const state = {
    version: 1,
    boxes: [{
      id: 'b1',
      frames: 60,
      patches: [
        {
          id: 'p1',
          kind: 'ai_chunk',
          in_frame: 10,
          out_frame: 40,
          prompt: 'trim me',
          seed: 7,
          spatial_mask: structuredClone(origMask),
        },
        {
          id: 'p_blocker',
          kind: 'ai_chunk',
          in_frame: 45,
          out_frame: 55,
          prompt: 'blocker',
          seed: 8,
        },
      ],
    }],
  };

  // Shrinking [10, 40) -> [15, 25) drops both original keyframes and inserts boundary keyframes at 15 and 24
  const trimmed = updatePatch(state, 0, 'p1', { in_frame: 15, out_frame: 25 });
  assert.deepEqual(trimmed.spatial_mask.keyframes.map((k) => k.frame), [15, 24]);
  assert.deepEqual(trimmed.spatial_mask.keyframes[0].file, overrideA);
  normalizeSpatialMask(trimmed.spatial_mask, {
    id: trimmed.id, strict: true, inFrame: trimmed.in_frame, outFrame: trimmed.out_frame,
  });
  for (let f = 15; f < 25; f++) {
    const expected = resolveSpatialMaskAtFrame(origMask, f);
    const actual = resolveSpatialMaskAtFrame(trimmed.spatial_mask, f);
    assert.deepEqual(actual.file, expected.file, `trimmed file mismatch at frame ${f}`);
    for (const k of ['tx', 'ty', 'sx', 'sy', 'rot_deg']) {
      assert.ok(Math.abs(actual.keyframes[0][k] - expected.keyframes[0][k]) < 1e-9, `trimmed ${k} mismatch at frame ${f}`);
    }
  }

  // Shrinking to a 1-frame patch [18, 19) yields a single keyframe at 18 without duplicates
  const oneFrame = updatePatch(state, 0, 'p1', { in_frame: 18, out_frame: 19 });
  assert.deepEqual(oneFrame.spatial_mask.keyframes.map((k) => k.frame), [18]);
  assert.deepEqual(oneFrame.spatial_mask.keyframes[0].file, overrideA);

  // Explicit out-of-range spatial_mask in updates still fails strict validation
  assert.throws(() => updatePatch(state, 0, 'p1', {
    in_frame: 15,
    out_frame: 25,
    spatial_mask: structuredClone(origMask),
  }));

  // Failed updatePatch (overlap conflict) does not mutate existing patch's spatial_mask
  const beforeConflict = structuredClone(state.boxes[0].patches[0].spatial_mask);
  assert.throws(() => updatePatch(state, 0, 'p1', { in_frame: 18, out_frame: 50 }));
  assert.deepEqual(state.boxes[0].patches[0].spatial_mask, beforeConflict);
});

test('PatchInspector preserves dilation_px and keyframes on saveSpatialMask and uploadSpatialMaskFile, keeping canvas bbox and omitting stale upload bbox', async () => {
  setupDomWithCanvas();
  const { PatchInspector } = await import('../../web/h3c_patch_inspector.mjs');

  const stageEl = document.createElement('div');
  stageEl.classList.add('h3c-stage');
  document.body.append(stageEl);

  const overrideFile = { filename: 'mask_override.png', subfolder: 'h3_previews', type: 'output' };
  const initialKeyframes = [
    { frame: 10, tx: 0, ty: 0, sx: 1, sy: 1, rot_deg: 0, file: overrideFile },
    { frame: 24, tx: 16, ty: -8, sx: 1.25, sy: 0.9, rot_deg: 12 },
  ];
  const patch = {
    id: 'p_anim',
    kind: 'ai_chunk',
    in_frame: 10,
    out_frame: 40,
    prompt: 'Track moving lantern',
    audio_mode: 'keep_original',
    bypass: false,
    spatial_mask: {
      file: { filename: 'lantern_mask.png', subfolder: 'h3_previews', type: 'output' },
      feather_px: 8,
      dilation_px: 4,
      invert: false,
      bbox: [0.1, 0.2, 0.3, 0.4],
      keyframes: structuredClone(initialKeyframes),
    },
  };
  const clip = { id: 'b1', frames: 60, patches: [patch] };
  const state = { version: 1, prompt: '', boxes: [clip], settings: { width: 640, height: 360 } };

  const editor = {
    state,
    status: {},
    host: {
      viewUrl: (file) => `/view?filename=${file.filename}`,
      connected: () => true,
      context: () => 39,
      runningBox: () => null,
    },
    commit: () => {},
    sync: () => {},
    _isPatchStale: () => false,
  };
  const studio = { stage: stageEl, editor, refresh: () => {} };

  const origFetch = globalThis.fetch;
  let uploadIdx = 0;
  globalThis.fetch = async () => {
    uploadIdx += 1;
    return {
      ok: true,
      json: async () => ({
        ok: true,
        file: { filename: `mask_v${uploadIdx}.png`, subfolder: 'h3_previews', type: 'output' },
      }),
    };
  };

  try {
    const inspector = new PatchInspector({ editor, studio });
    document.body.append(inspector.root);
    inspector.show('b1', 'p_anim');

    // Initial status line reports feather, non-zero dilation, and keyframe count
    assert.equal(
      inspector.maskStatusEl.textContent,
      'Mask active: lantern_mask.png (feather 8px, dilation 4px, 2 keyframes).',
    );
    assert.equal(inspector.maskStatusEl.hidden, false);

    // 1. Canvas save preserves dilation_px, keyframes (with file override), and computed bbox
    inspector.openMaskEditor();
    await inspector.saveSpatialMask();
    assert.equal(clip.patches[0].spatial_mask.file.filename, 'mask_v1.png');
    assert.equal(clip.patches[0].spatial_mask.feather_px, 8);
    assert.equal(clip.patches[0].spatial_mask.dilation_px, 4);
    assert.deepEqual(clip.patches[0].spatial_mask.bbox, [0.1, 0.2, 0.3, 0.4]);
    assert.deepEqual(clip.patches[0].spatial_mask.keyframes, initialKeyframes);

    // 2. Replacement file upload preserves dilation_px and keyframes, and omits stale bbox
    const fakeFile = new Blob([new Uint8Array([137, 80, 78, 71])], { type: 'image/png' });
    await inspector.uploadSpatialMaskFile(fakeFile);
    assert.equal(clip.patches[0].spatial_mask.file.filename, 'mask_v2.png');
    assert.equal(clip.patches[0].spatial_mask.dilation_px, 4);
    assert.equal('bbox' in clip.patches[0].spatial_mask, false);
    assert.deepEqual(clip.patches[0].spatial_mask.keyframes, initialKeyframes);
  } finally {
    globalThis.fetch = origFetch;
  }
});

test('PatchInspector Dilation px input and inline Mask keyframes controls add, edit, validate, and remove keyframes', async () => {
  setupDomWithCanvas();
  const { PatchInspector } = await import('../../web/h3c_patch_inspector.mjs');
  const { MAX_MASK_DILATION_PX } = await import('../../web/h3c_timeline_model.mjs');

  const stageEl = document.createElement('div');
  stageEl.classList.add('h3c-stage');
  document.body.append(stageEl);

  const overrideFile = { filename: 'custom_kf.png', subfolder: 'h3_previews', type: 'output' };
  const unmaskedPatch = {
    id: 'p_empty',
    kind: 'ai_chunk',
    in_frame: 0,
    out_frame: 10,
    prompt: 'No mask yet',
    audio_mode: 'keep_original',
    bypass: false,
  };
  const maskedPatch = {
    id: 'p_masked',
    kind: 'ai_chunk',
    in_frame: 10,
    out_frame: 40,
    prompt: 'Animate mask',
    audio_mode: 'keep_original',
    bypass: false,
    spatial_mask: {
      file: { filename: 'lantern_mask.png', subfolder: 'h3_previews', type: 'output' },
      feather_px: 8,
      invert: false,
    },
  };
  const clip = { id: 'b1', frames: 60, patches: [unmaskedPatch, maskedPatch] };
  const state = { version: 1, prompt: '', boxes: [clip], settings: { width: 640, height: 360 } };

  let playheadFrame = 55; // deliberately past out_frame to verify clamping to out_frame - 1
  const editor = {
    state,
    status: {},
    readOnly: [],
    get playheadFrame() { return playheadFrame; },
    host: {
      viewUrl: (file) => `/view?filename=${file.filename}`,
      connected: () => true,
      context: () => 39,
      runningBox: () => null,
    },
    commit: () => {},
    sync: () => {},
    _isPatchStale: () => false,
  };
  const studio = {
    stage: stageEl,
    editor,
    currentPlayheadFrame: () => playheadFrame,
    refresh: () => {},
  };

  const inspector = new PatchInspector({ editor, studio });
  document.body.append(inspector.root);

  // 1. Without a base spatial_mask, dilation and keyframe controls are disabled
  inspector.show('b1', 'p_empty');
  assert.equal(inspector.maskDilationInput.getAttribute('aria-label'), null);
  assert.equal(inspector.maskDilationInput.getAttribute('aria-description'), 'Mask dilation radius in pixels');
  assert.equal(inspector.maskKfRotInput.getAttribute('aria-label'), null);
  assert.equal(inspector.maskKfRotInput.getAttribute('aria-description'), 'Mask keyframe rotation degrees');
  assert.equal(inspector.maskDilationInput.disabled, true);
  assert.equal(inspector.maskKfAddBtn.disabled, true);
  assert.equal(inspector.maskKfRemoveBtn.disabled, true);
  assert.equal(inspector.maskKfEditorEl.hidden, true);

  // 2. Switch to masked patch -> dilation and + Add keyframe enabled, Remove disabled until a keyframe exists
  inspector.show('b1', 'p_masked');
  assert.equal(inspector.maskDilationInput.disabled, false);
  assert.equal(inspector.maskKfAddBtn.disabled, false);
  assert.equal(inspector.maskKfRemoveBtn.disabled, true);
  assert.equal(inspector.maskStatusEl.textContent, 'Mask active: lantern_mask.png (feather 8px).');

  // 3. Edit Dilation px (and test clamping to MAX_MASK_DILATION_PX)
  inspector.maskDilationInput.value = '4';
  inspector.maskDilationInput.dispatchEvent({ type: 'change', target: inspector.maskDilationInput });
  assert.equal(clip.patches[1].spatial_mask.dilation_px, 4);
  assert.equal(inspector.maskStatusEl.textContent, 'Mask active: lantern_mask.png (feather 8px, dilation 4px).');

  inspector.maskDilationInput.value = String(MAX_MASK_DILATION_PX + 50);
  inspector.maskDilationInput.dispatchEvent({ type: 'change', target: inspector.maskDilationInput });
  assert.equal(clip.patches[1].spatial_mask.dilation_px, MAX_MASK_DILATION_PX);
  inspector.maskDilationInput.value = '4';
  inspector.maskDilationInput.dispatchEvent({ type: 'change', target: inspector.maskDilationInput });

  // 4. Add first keyframe with playhead=55 -> clamped to out_frame - 1 = 39
  inspector.maskKfAddBtn.click();
  assert.equal(clip.patches[1].spatial_mask.keyframes.length, 1);
  assert.equal(clip.patches[1].spatial_mask.keyframes[0].frame, 39);
  assert.equal(inspector.maskKfEditorEl.hidden, false);
  assert.equal(inspector.maskKfRemoveBtn.disabled, false);
  assert.equal(
    inspector.maskStatusEl.textContent,
    'Mask active: lantern_mask.png (feather 8px, dilation 4px, 1 keyframe).',
  );

  // 5. Add second keyframe with playhead=2 (below in_frame=10) -> clamped to in_frame = 10, chips sorted [f10, f39]
  playheadFrame = 2;
  inspector.maskKfAddBtn.click();
  assert.deepEqual(clip.patches[1].spatial_mask.keyframes.map((k) => k.frame), [10, 39]);
  const chips = [...inspector.maskKfListEl.childNodes];
  assert.deepEqual(chips.map((c) => c.textContent), ['f10', 'f39']);
  assert.equal(chips[0].getAttribute('aria-pressed'), 'true');
  assert.equal(
    inspector.maskStatusEl.textContent,
    'Mask active: lantern_mask.png (feather 8px, dilation 4px, 2 keyframes).',
  );

  // 6. Attach a custom file override to f10, re-render, and verify badge + preservation across affine edits
  clip.patches[1].spatial_mask.keyframes[0].file = structuredClone(overrideFile);
  inspector.render();
  assert.equal(inspector.maskKfFileBadgeEl.hidden, false);
  assert.equal(inspector.maskKfFileBadgeEl.textContent, 'File override: custom_kf.png');

  inspector.maskKfTxInput.value = '14';
  inspector.maskKfTxInput.dispatchEvent({ type: 'change', target: inspector.maskKfTxInput });
  inspector.maskKfTyInput.value = '-6';
  inspector.maskKfTyInput.dispatchEvent({ type: 'change', target: inspector.maskKfTyInput });
  inspector.maskKfSxInput.value = '1.25';
  inspector.maskKfSxInput.dispatchEvent({ type: 'change', target: inspector.maskKfSxInput });
  inspector.maskKfSyInput.value = '0.85';
  inspector.maskKfSyInput.dispatchEvent({ type: 'change', target: inspector.maskKfSyInput });
  inspector.maskKfRotInput.value = '15';
  inspector.maskKfRotInput.dispatchEvent({ type: 'change', target: inspector.maskKfRotInput });

  assert.deepEqual(clip.patches[1].spatial_mask.keyframes[0], {
    frame: 10,
    tx: 14,
    ty: -6,
    sx: 1.25,
    sy: 0.85,
    rot_deg: 15,
    file: overrideFile,
  });

  // 7. Validation: reject sx <= 0, sy <= 0, and duplicate frame; clamp out-of-range frame
  inspector.maskKfSxInput.value = '0';
  inspector.maskKfSxInput.dispatchEvent({ type: 'change', target: inspector.maskKfSxInput });
  assert.equal(clip.patches[1].spatial_mask.keyframes[0].sx, 1.25);
  assert.equal(inspector.maskStatusEl.classList.contains('problem'), true);

  inspector.maskKfSyInput.value = '-2';
  inspector.maskKfSyInput.dispatchEvent({ type: 'change', target: inspector.maskKfSyInput });
  assert.equal(clip.patches[1].spatial_mask.keyframes[0].sy, 0.85);
  assert.equal(inspector.maskStatusEl.classList.contains('problem'), true);

  inspector.maskKfFrameInput.value = '39';
  inspector.maskKfFrameInput.dispatchEvent({ type: 'change', target: inspector.maskKfFrameInput });
  assert.deepEqual(clip.patches[1].spatial_mask.keyframes.map((k) => k.frame), [10, 39]);
  assert.equal(inspector.maskStatusEl.classList.contains('problem'), true);

  // Move f10 to 24 -> re-sorts cleanly and preserves file override
  inspector.maskKfFrameInput.value = '24';
  inspector.maskKfFrameInput.dispatchEvent({ type: 'change', target: inspector.maskKfFrameInput });
  assert.deepEqual(clip.patches[1].spatial_mask.keyframes.map((k) => k.frame), [24, 39]);
  assert.deepEqual(clip.patches[1].spatial_mask.keyframes[0].file, overrideFile);

  // Out-of-range frame 999 clamps to 39 (duplicate -> rejected), 5 clamps to 10 (valid)
  inspector.maskKfFrameInput.value = '5';
  inspector.maskKfFrameInput.dispatchEvent({ type: 'change', target: inspector.maskKfFrameInput });
  assert.deepEqual(clip.patches[1].spatial_mask.keyframes.map((k) => k.frame), [10, 39]);

  // 8. Read-only mode disables dilation and keyframe controls
  editor.readOnly = ['future-feature'];
  inspector.render();
  assert.equal(inspector.maskDilationInput.disabled, true);
  assert.equal(inspector.maskKfAddBtn.disabled, true);
  assert.equal(inspector.maskKfRemoveBtn.disabled, true);
  assert.equal(inspector.maskKfTxInput.disabled, true);
  editor.readOnly = [];
  inspector.render();

  // 9. Remove both keyframes -> keyframes property is deleted when list becomes empty
  inspector.maskKfRemoveBtn.click();
  assert.deepEqual(clip.patches[1].spatial_mask.keyframes.map((k) => k.frame), [39]);
  inspector.maskKfRemoveBtn.click();
  assert.equal('keyframes' in clip.patches[1].spatial_mask, false);
  assert.equal(inspector.maskKfEditorEl.hidden, true);
  assert.equal(inspector.maskKfRemoveBtn.disabled, true);
});

test('PatchInspector updates mask keyframe chips in place and restores focus across list edits', async () => {
  setupDomWithCanvas();
  const { PatchInspector } = await import('../../web/h3c_patch_inspector.mjs');

  const stageEl = document.createElement('div');
  document.body.append(stageEl);

  const maskedPatch = {
    id: 'p_kf_focus',
    kind: 'ai_chunk',
    in_frame: 10,
    out_frame: 40,
    prompt: 'Keyframe focus test',
    audio_mode: 'keep_original',
    bypass: false,
    spatial_mask: {
      file: { filename: 'lantern_mask.png', subfolder: 'h3_previews', type: 'output' },
      feather_px: 4,
      invert: false,
    },
  };
  const shortPatch = {
    id: 'p_short',
    kind: 'ai_chunk',
    in_frame: 40,
    out_frame: 42,
    prompt: 'Two-frame patch',
    audio_mode: 'keep_original',
    bypass: false,
    spatial_mask: {
      file: { filename: 'short_mask.png', subfolder: 'h3_previews', type: 'output' },
      feather_px: 0,
      invert: false,
    },
  };
  const clip = { id: 'b1', frames: 60, patches: [maskedPatch, shortPatch] };
  const state = { version: 1, prompt: '', boxes: [clip], settings: { width: 640, height: 360 } };

  let playheadFrame = 10;
  const editor = {
    state,
    status: {},
    readOnly: [],
    get playheadFrame() { return playheadFrame; },
    host: {
      viewUrl: (file) => `/view?filename=${file.filename}`,
      connected: () => true,
      context: () => 39,
      runningBox: () => null,
    },
    commit: () => {},
    sync: () => {},
    _isPatchStale: () => false,
  };
  const studio = {
    stage: stageEl,
    editor,
    currentPlayheadFrame: () => playheadFrame,
    refresh: () => {},
  };

  const inspector = new PatchInspector({ editor, studio });
  document.body.append(inspector.root);
  inspector.show('b1', 'p_kf_focus');

  // Seed two keyframes: f10 and f25
  playheadFrame = 10;
  inspector.maskKfAddBtn.click();
  playheadFrame = 25;
  inspector.maskKfAddBtn.click();
  const chipsBefore = [...inspector.maskKfListEl.childNodes];
  assert.deepEqual(chipsBefore.map((c) => c.textContent), ['f10', 'f25']);
  assert.equal(chipsBefore[0].getAttribute('aria-pressed'), 'false');
  assert.equal(chipsBefore[1].getAttribute('aria-pressed'), 'true');

  // 1. Switching keyframes updates aria-pressed in place without detaching or dropping focus
  chipsBefore[0].focus();
  assert.equal(document.activeElement, chipsBefore[0]);
  chipsBefore[0].click();
  const chipsAfterSwitch = [...inspector.maskKfListEl.childNodes];
  assert.equal(chipsAfterSwitch[0], chipsBefore[0]);
  assert.equal(chipsAfterSwitch[1], chipsBefore[1]);
  assert.equal(chipsAfterSwitch[0].getAttribute('aria-pressed'), 'true');
  assert.equal(chipsAfterSwitch[1].getAttribute('aria-pressed'), 'false');
  assert.equal(document.activeElement, chipsBefore[0]);
  assert.equal(document.activeElement.isConnected, true);

  // 2. Toggling read-only mode updates chip disabled state in place without rebuilding chips
  editor.readOnly = ['future-feature'];
  inspector.render();
  const chipsReadOnly = [...inspector.maskKfListEl.childNodes];
  assert.equal(chipsReadOnly[0], chipsBefore[0]);
  assert.equal(chipsReadOnly[1], chipsBefore[1]);
  assert.equal(chipsReadOnly[0].disabled, true);
  assert.equal(chipsReadOnly[1].disabled, true);
  editor.readOnly = [];
  inspector.render();
  assert.equal([...inspector.maskKfListEl.childNodes][0], chipsBefore[0]);
  assert.equal(chipsBefore[0].disabled, false);

  // 3. Structural rebuild while a chip is focused restores focus to the matching frame chip
  chipsBefore[0].focus();
  clip.patches[0].spatial_mask.keyframes[0].file = {
    filename: 'override_10.png',
    subfolder: 'h3_previews',
    type: 'output',
  };
  inspector.render();
  const chipsRebuilt = [...inspector.maskKfListEl.childNodes];
  assert.notEqual(chipsRebuilt[0], chipsBefore[0]);
  assert.equal(document.activeElement, chipsRebuilt[0]);
  assert.equal(document.activeElement.isConnected, true);
  assert.equal(document.activeElement.dataset.maskKeyframeFrame, '10');

  // 4. Editing maskKfFrameInput rebuilds the chip list without stealing focus from the input
  inspector.maskKfFrameInput.focus();
  inspector.maskKfFrameInput.value = '30';
  inspector.maskKfFrameInput.dispatchEvent({ type: 'change', target: inspector.maskKfFrameInput });
  assert.deepEqual(clip.patches[0].spatial_mask.keyframes.map((k) => k.frame), [25, 30]);
  assert.equal(document.activeElement, inspector.maskKfFrameInput);

  // 5. Rendering when focus is elsewhere never moves focus into the keyframe strip
  inspector.maskDilationInput.focus();
  inspector.render();
  assert.equal(document.activeElement, inspector.maskDilationInput);

  // 6. Removing a focused chip restores focus to the next active chip, then to + Add keyframe when empty
  const chipsBeforeRemove = [...inspector.maskKfListEl.childNodes];
  chipsBeforeRemove[1].focus(); // f30 (active)
  inspector.removeMaskKeyframe(30);
  const chipsOneLeft = [...inspector.maskKfListEl.childNodes];
  assert.equal(chipsOneLeft.length, 1);
  assert.equal(document.activeElement, chipsOneLeft[0]);
  assert.equal(document.activeElement.dataset.maskKeyframeFrame, '25');
  assert.equal(document.activeElement.isConnected, true);

  inspector.removeMaskKeyframe(25);
  assert.equal(inspector.maskKfListEl.childNodes.length, 0);
  assert.equal(document.activeElement, inspector.maskKfAddBtn);
  assert.equal(document.activeElement.isConnected, true);

  // 7. Clicking Remove while focused on Remove restores focus to + Add keyframe when last keyframe is deleted
  playheadFrame = 15;
  inspector.maskKfAddBtn.click();
  inspector.maskKfRemoveBtn.focus();
  inspector.maskKfRemoveBtn.click();
  assert.equal(inspector.maskKfRemoveBtn.disabled, true);
  assert.equal(document.activeElement, inspector.maskKfAddBtn);

  // 8. Clicking + Add keyframe when every patch frame becomes filled restores focus to the new active chip
  inspector.show('b1', 'p_short');
  playheadFrame = 40;
  inspector.maskKfAddBtn.focus();
  inspector.maskKfAddBtn.click();
  assert.equal(inspector.maskKfAddBtn.disabled, false);
  assert.equal(document.activeElement, inspector.maskKfAddBtn);

  playheadFrame = 41;
  inspector.maskKfAddBtn.click();
  assert.equal(inspector.maskKfAddBtn.disabled, true);
  const shortChips = [...inspector.maskKfListEl.childNodes];
  assert.deepEqual(shortChips.map((c) => c.textContent), ['f40', 'f41']);
  assert.equal(document.activeElement, shortChips[1]);
  assert.equal(document.activeElement.isConnected, true);
});

test('contain-box pointer projection maps all four corners within 1px for 9:16 portrait, 1:1 square, and 21:9 ultrawide clips', async () => {
  setupDomWithCanvas();
  const { PatchInspector, computeContainRect } = await import('../../web/h3c_patch_inspector.mjs');

  const cases = [
    { label: '9:16 portrait', vw: 1080, vh: 1920, box: { left: 40, top: 20, width: 640, height: 360 } },
    { label: '1:1 square', vw: 512, vh: 512, box: { left: 10, top: 15, width: 640, height: 360 } },
    { label: '21:9 ultrawide', vw: 2520, vh: 1080, box: { left: 100, top: 50, width: 640, height: 360 } },
  ];

  for (const tc of cases) {
    const stageEl = document.createElement('div');
    stageEl.classList.add('h3cx-stage');
    const video = document.createElement('video');
    video.videoWidth = tc.vw;
    video.videoHeight = tc.vh;
    stageEl.append(video);
    document.body.append(stageEl);

    const patch = {
      id: 'p1', kind: 'ai_chunk', in_frame: 0, out_frame: 30,
      prompt: 'test', audio_mode: 'keep_original', bypass: false,
    };
    const state = { version: 1, prompt: '', boxes: [{ id: 'b1', frames: 60, patches: [patch] }] };
    const editor = {
      state, status: {}, readOnly: [], playheadFrame: 10,
      host: { viewUrl: (f) => `/view?filename=${f.filename}`, connected: () => true, context: () => 39, runningBox: () => null },
      commit: () => {}, sync: () => {},
    };
    const studio = { stage: stageEl, editor, currentPlayheadFrame: () => 10, refresh: () => {} };
    const inspector = new PatchInspector({ editor, studio });
    document.body.append(inspector.root);
    inspector.show('b1', 'p1');
    inspector.openMaskEditor();

    const canvas = inspector._maskCanvasEl;
    assert.equal(canvas.width, tc.vw, `${tc.label}: canvas width`);
    assert.equal(canvas.height, tc.vh, `${tc.label}: canvas height`);
    canvas.getBoundingClientRect = () => tc.box;

    const inner = computeContainRect(tc.box, tc.vw, tc.vh);
    const corners = [
      { clientX: inner.left, clientY: inner.top, expectX: 0, expectY: 0 },
      { clientX: inner.left + inner.width, clientY: inner.top, expectX: tc.vw, expectY: 0 },
      { clientX: inner.left, clientY: inner.top + inner.height, expectX: 0, expectY: tc.vh },
      { clientX: inner.left + inner.width, clientY: inner.top + inner.height, expectX: tc.vw, expectY: tc.vh },
    ];

    for (const c of corners) {
      inspector._maskStrokes = [];
      canvas.dispatchEvent({
        type: 'pointerdown', clientX: c.clientX, clientY: c.clientY, pointerId: 1, button: 0, preventDefault() {},
      });
      canvas.dispatchEvent({
        type: 'pointerup', clientX: c.clientX, clientY: c.clientY, pointerId: 1, button: 0, preventDefault() {},
      });
      const pt = inspector._maskStrokes[0]?.points?.[0];
      assert.ok(pt, `${tc.label}: stroke recorded`);
      assert.ok(Math.abs(pt.x - c.expectX) <= 1, `${tc.label}: x=${pt.x} expected ${c.expectX}`);
      assert.ok(Math.abs(pt.y - c.expectY) <= 1, `${tc.label}: y=${pt.y} expected ${c.expectY}`);
    }
    inspector.closeMaskEditor({ restoreFocus: false });
  }
});

test('mask editor attaches loadedmetadata listener on fallback 640x360 and resizes canvas and reticle when video dimensions arrive', async () => {
  setupDomWithCanvas();
  const { PatchInspector } = await import('../../web/h3c_patch_inspector.mjs');

  const stageEl = document.createElement('div');
  stageEl.classList.add('h3cx-stage');
  const video = document.createElement('video');
  video.videoWidth = 0;
  video.videoHeight = 0;
  stageEl.append(video);
  document.body.append(stageEl);

  const patch = {
    id: 'p1', kind: 'ai_chunk', in_frame: 0, out_frame: 30,
    prompt: 'test', audio_mode: 'keep_original', bypass: false,
  };
  const state = { version: 1, prompt: '', boxes: [{ id: 'b1', frames: 60, patches: [patch] }] };
  const editor = {
    state, status: {}, readOnly: [], playheadFrame: 10,
    host: { viewUrl: (f) => `/view?filename=${f.filename}`, connected: () => true, context: () => 39, runningBox: () => null },
    commit: () => {}, sync: () => {},
  };
  const studio = { stage: stageEl, editor, currentPlayheadFrame: () => 10, refresh: () => {} };
  const inspector = new PatchInspector({ editor, studio });
  document.body.append(inspector.root);
  inspector.show('b1', 'p1');
  inspector.openMaskEditor();

  // Before metadata loads: falls back to 640x360
  assert.equal(inspector._maskCanvasEl.width, 640);
  assert.equal(inspector._maskCanvasEl.height, 360);
  assert.equal(inspector._maskReticleCanvasEl.width, 640);
  assert.equal(inspector._maskReticleCanvasEl.height, 360);

  // Metadata arrives with 9:16 portrait dimensions
  video.videoWidth = 1080;
  video.videoHeight = 1920;
  video.dispatchEvent({ type: 'loadedmetadata', target: video });

  assert.equal(inspector._maskCanvasEl.width, 1080);
  assert.equal(inspector._maskCanvasEl.height, 1920);
  assert.equal(inspector._maskReticleCanvasEl.width, 1080);
  assert.equal(inspector._maskReticleCanvasEl.height, 1920);
  assert.equal(inspector._maskVideoMetaTarget, null, 'listener detached after resize');
});

test('PatchInspector applies active keyframe transform and override file in mask editor and supports Paint, Upload, and Clear overrides', async () => {
  setupDomWithCanvas();
  const { PatchInspector } = await import('../../web/h3c_patch_inspector.mjs');
  const { normalizeSpatialMask } = await import('../../web/h3c_timeline_model.mjs');

  const stageEl = document.createElement('div');
  stageEl.classList.add('h3cx-stage');
  document.body.append(stageEl);

  const baseFile = { filename: 'base_mask.png', subfolder: 'h3_previews', type: 'output' };
  const uploadedOverride = { filename: 'uploaded_kf.png', subfolder: 'h3_previews', type: 'output' };
  const paintedOverride = { filename: 'painted_kf.png', subfolder: 'h3_previews', type: 'output' };
  const uploadQueue = [uploadedOverride, paintedOverride];
  let stagePreviewSyncs = 0;

  const patch = {
    id: 'p_kf',
    kind: 'ai_chunk',
    in_frame: 10,
    out_frame: 40,
    prompt: 'Track object',
    audio_mode: 'keep_original',
    bypass: false,
    spatial_mask: {
      file: structuredClone(baseFile),
      feather_px: 10,
      invert: false,
      keyframes: [
        { frame: 10, tx: 24, ty: -12, sx: 1.5, sy: 0.75, rot_deg: 30 },
        { frame: 30, tx: -10, ty: 8, sx: 1, sy: 1, rot_deg: 0 },
      ],
    },
  };
  const clip = { id: 'b1', frames: 60, patches: [patch] };
  const state = { version: 1, prompt: '', boxes: [clip] };
  const editor = {
    state, status: {}, readOnly: [], playheadFrame: 10,
    host: {
      viewUrl: (f) => `/view?filename=${f.filename}`,
      uploadPatchMask: async () => uploadQueue.shift(),
      connected: () => true, context: () => 39, runningBox: () => null,
    },
    commit: () => {}, sync: () => {},
  };
  const seekCalls = [];
  const studio = {
    stage: stageEl,
    editor,
    currentPlayheadFrame: () => 10,
    refresh: () => {},
    seekClipLocalFrame: (boxId, frame) => { seekCalls.push({ boxId, frame }); },
    syncStageMaskPreview: () => { stagePreviewSyncs += 1; },
  };

  const inspector = new PatchInspector({ editor, studio });
  document.body.append(inspector.root);
  inspector.show('b1', 'p_kf');

  // 1a. Opening base mask editor (keyframeFrame=null) on keyframed patch loads base file with identity transform
  inspector.openMaskEditor();
  assert.equal(inspector._maskSaveTargetFrame, null);
  assert.equal(inspector._maskBaseTransform, null, 'base mask edit must use identity transform');
  assert.equal(inspector._maskBaseImage?.src, '/view?filename=base_mask.png');
  const baseOps = inspector._maskCanvasEl._ops;
  assert.equal(baseOps.some(([op]) => op === 'rotate'), false, 'base mask edit must not bake keyframe rotation');
  inspector.closeMaskEditor({ restoreFocus: false });

  // 1b. Opening keyframe mask editor (keyframeFrame=10) applies active keyframe transform (f10)
  inspector.openMaskEditor({ keyframeFrame: 10 });
  const ops10 = inspector._maskCanvasEl._ops;
  assert.ok(ops10.some(([op, x, y]) => op === 'translate' && x === 344 && y === 168), 'translates to (cx + tx, cy + ty)');
  assert.ok(ops10.some(([op, rad]) => op === 'rotate' && Math.abs(rad - (30 * Math.PI) / 180) < 1e-6), 'rotates by rot_deg');
  assert.ok(ops10.some(([op, sx, sy]) => op === 'scale' && sx === 1.5 && sy === 0.75), 'scales by (sx, sy)');
  inspector.closeMaskEditor({ restoreFocus: false });

  // 2. Initially no override file -> Clear disabled, Paint/Upload enabled, accessible group/labels set
  assert.equal(inspector.maskKfFileActionsEl.getAttribute('role'), 'group');
  assert.equal(inspector.maskKfPaintBtn.getAttribute('aria-label'), 'Paint mask override for f10');
  assert.equal(inspector.maskKfUploadBtn.getAttribute('aria-label'), 'Upload mask override PNG for f10');
  assert.equal(inspector.maskKfClearFileBtn.getAttribute('aria-label'), 'Clear mask override for f10');
  assert.equal(inspector.maskKfClearFileBtn.disabled, true);
  assert.equal(inspector.maskKfPaintBtn.disabled, false);
  assert.equal(inspector.maskKfUploadBtn.disabled, false);

  // 3. Upload override file on f30
  inspector.selectMaskKeyframe(30);
  assert.equal(inspector.maskKfPaintBtn.getAttribute('aria-label'), 'Paint mask override for f30');
  await inspector.uploadMaskKeyframeFile(new Blob([new Uint8Array([1, 2, 3])], { type: 'image/png' }));
  assert.deepEqual(clip.patches[0].spatial_mask.keyframes[1].file, uploadedOverride);
  assert.deepEqual(clip.patches[0].spatial_mask.file, baseFile, 'base mask file preserved');
  assert.equal(inspector.maskKfFileBadgeEl.hidden, false);
  assert.equal(inspector.maskKfFileBadgeEl.textContent, 'File override: uploaded_kf.png');
  assert.equal(inspector.maskKfClearFileBtn.disabled, false);

  // Opening keyframe mask editor on f30 loads the override file
  inspector.openMaskEditor({ keyframeFrame: 30 });
  assert.equal(inspector._maskBaseImage?.src, '/view?filename=uploaded_kf.png');
  inspector.closeMaskEditor({ restoreFocus: false });

  // 4. Paint override on f10 seeks Stage, saves override, and resets affine transform to identity (no double-transform)
  inspector.selectMaskKeyframe(10);
  inspector.maskKfPaintBtn.click();
  assert.equal(inspector._maskOpen, true);
  assert.equal(inspector._maskSaveTargetFrame, 10);
  assert.equal(inspector._maskSaveOverlayBtn.textContent, 'Save mask (f10)');
  assert.deepEqual(seekCalls.at(-1), { boxId: 'b1', frame: 10 }, 'paintMaskKeyframe seeks Stage to targetFrame');
  await inspector.saveSpatialMask();
  assert.deepEqual(clip.patches[0].spatial_mask.keyframes[0].file, paintedOverride);
  assert.equal(clip.patches[0].spatial_mask.keyframes[0].tx, 0, 'painted keyframe resets tx to 0');
  assert.equal(clip.patches[0].spatial_mask.keyframes[0].ty, 0, 'painted keyframe resets ty to 0');
  assert.equal(clip.patches[0].spatial_mask.keyframes[0].sx, 1, 'painted keyframe resets sx to 1');
  assert.equal(clip.patches[0].spatial_mask.keyframes[0].sy, 1, 'painted keyframe resets sy to 1');
  assert.equal(clip.patches[0].spatial_mask.keyframes[0].rot_deg, 0, 'painted keyframe resets rot_deg to 0');
  assert.equal(inspector._maskBaseTransform, null, '_maskBaseTransform reset to null after painted save');
  assert.deepEqual(clip.patches[0].spatial_mask.file, baseFile, 'base mask file still preserved');
  inspector.closeMaskEditor({ restoreFocus: false });

  // Schema validates strictly against patch bounds
  const validated = normalizeSpatialMask(clip.patches[0].spatial_mask, { id: 'p_kf', strict: true, inFrame: 10, outFrame: 40 });
  assert.deepEqual(validated.keyframes[0].file, paintedOverride);
  assert.deepEqual(validated.keyframes[1].file, uploadedOverride);

  // 5. Clear override on f10 removes keyframes[0].file, returns to inherited base mask, and restores focus from disabled Clear btn
  inspector.maskKfClearFileBtn.focus();
  inspector.maskKfClearFileBtn.click();
  assert.equal('file' in clip.patches[0].spatial_mask.keyframes[0], false);
  assert.equal(inspector.maskKfFileBadgeEl.hidden, true);
  assert.equal(inspector.maskKfClearFileBtn.disabled, true);
  assert.equal(document.activeElement, inspector.maskKfUploadBtn, 'focus restored to Upload after Clear disables');
  assert.ok(stagePreviewSyncs > 0, 'Stage preview notified on keyframe mask edits');
});

test('Studio live Stage mask preview renders interpolated transforms, switches hold-forward files, caches images, guards stale loads, and hides outside range or during painting', async () => {
  setupDomWithCanvas();
  const origMatchMedia = globalThis.matchMedia;
  const origMutationObserver = globalThis.MutationObserver;
  const origResizeObserver = globalThis.ResizeObserver;
  const origInnerWidth = globalThis.innerWidth;
  const origInnerHeight = globalThis.innerHeight;
  globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  globalThis.ResizeObserver = class { observe() {} disconnect() {} };
  globalThis.innerWidth = 1280;
  globalThis.innerHeight = 800;
  const { Studio } = await import('../../web/h3c_studio.mjs');

  const origImage = globalThis.Image;
  const loadedUrls = [];
  const pendingImages = [];
  let deferImages = false;
  globalThis.Image = class TrackedImage {
    set src(v) {
      this._src = v;
      loadedUrls.push(v);
      if (deferImages) {
        pendingImages.push(this);
      } else {
        this.onload?.();
      }
    }
    get src() { return this._src; }
  };

  try {
    const baseFile = { filename: 'base.png', subfolder: 'h3_previews', type: 'output' };
    const overrideFile = { filename: 'mid_override.png', subfolder: 'h3_previews', type: 'output' };
    const patch = {
      id: 'p1',
      kind: 'ai_chunk',
      in_frame: 10,
      out_frame: 40,
      prompt: 'Track',
      audio_mode: 'keep_original',
      bypass: false,
      spatial_mask: {
        file: baseFile,
        feather_px: 8,
        invert: false,
        keyframes: [
          { frame: 10, tx: 0, ty: 0, sx: 1, sy: 1, rot_deg: 0 },
          { frame: 30, tx: 40, ty: -20, sx: 2, sy: 1.5, rot_deg: 20, file: overrideFile },
        ],
      },
    };
    const clip = { id: 'b1', frames: 60, patches: [patch] };
    const state = { version: 1, prompt: '', boxes: [clip], settings: { width: 640, height: 360 } };

    let playheadFrame = 5;
    const editor = {
      state,
      status: {},
      statusOf: () => ({}),
      readOnly: [],
      selected: 0,
      get playheadFrame() { return playheadFrame; },
      setPlayhead(f) { playheadFrame = f; this.onPlayheadChange?.(); },
      box: () => clip,
      host: {
        viewUrl: (f) => `/view?filename=${f.filename}`,
        timelineSize: () => [640, 360],
        connected: () => true,
        context: () => 39,
        runningBox: () => null,
      },
      commit: () => {},
      sync: () => {},
    };

    const studio = new Studio();
    studio.root.hidden = false;
    studio.host = { editor, viewUrl: editor.host.viewUrl, timelineSize: editor.host.timelineSize };
    studio.refreshPlayer = () => {};
    studio.inspectorTarget = { kind: 'patch', boxId: 'b1', patchId: 'p1' };
    studio.view = 'take';
    studio.patchInspector.show('b1', 'p1');

    // Mount a stage video element so syncPlayhead works
    const video = document.createElement('video');
    video.videoWidth = 640;
    video.videoHeight = 360;
    video.dataset.view = 'take';
    video.dataset.box = 'b1';
    video.currentTime = 5 / 24;
    studio.screen.append(video);

    // Preview canvas is present and non-interactive (aria-hidden + pointer-events: none in CSS)
    assert.ok(studio.stageMaskPreview);
    assert.equal(studio.stageMaskPreview.getAttribute('aria-hidden'), 'true');
    const styleEl = document.getElementById('h3cx-style');
    assert.match(styleEl?.textContent ?? '', /\.h3cx-stage-mask-preview[^}]*pointer-events:\s*none/);

    // 1. Outside patch range (frame 5 < 10) -> hidden
    studio.syncPlayhead(video);
    assert.equal(studio.stageMaskPreview.hidden, true);

    // 2. Inside patch range at midpoint frame 20 -> visible with interpolated transform (tx=20, ty=-10, sx=1.5, sy=1.25, rot=10)
    studio.stageMaskPreview._ops.length = 0;
    video.currentTime = 20 / 24;
    studio.syncPlayhead(video);
    assert.equal(studio.stageMaskPreview.hidden, false);
    assert.deepEqual(loadedUrls, ['/view?filename=base.png']);
    const midOps = studio.stageMaskPreview._ops;
    assert.ok(midOps.some(([op, x, y]) => op === 'translate' && Math.abs(x - 340) < 1e-6 && Math.abs(y - 170) < 1e-6));
    assert.ok(midOps.some(([op, rad]) => op === 'rotate' && Math.abs(rad - (10 * Math.PI) / 180) < 1e-6));
    assert.ok(midOps.some(([op, sx, sy]) => op === 'scale' && Math.abs(sx - 1.5) < 1e-6 && Math.abs(sy - 1.25) < 1e-6));

    // 3. Scrubbing to frame 30 switches to hold-forward override file
    video.currentTime = 30 / 24;
    studio.syncPlayhead(video);
    assert.equal(studio.stageMaskPreview.hidden, false);
    assert.deepEqual(loadedUrls, ['/view?filename=base.png', '/view?filename=mid_override.png']);

    // 4. Scrubbing back to frame 20 hits image cache (no new Image request)
    video.currentTime = 20 / 24;
    studio.syncPlayhead(video);
    assert.equal(loadedUrls.length, 2, 'cached mask image reused without reloading');

    // 5. Editing a numeric keyframe input updates Stage preview immediately without closing inspector
    studio.stageMaskPreview._ops.length = 0;
    studio.patchInspector.selectMaskKeyframe(10);
    studio.patchInspector.maskKfTxInput.value = '10';
    studio.patchInspector.maskKfTxInput.dispatchEvent({ type: 'change', target: studio.patchInspector.maskKfTxInput });
    // At frame 20 (midpoint between tx=10 at f10 and tx=40 at f30) -> tx=25 -> cx+tx = 345
    assert.ok(
      studio.stageMaskPreview._ops.some(([op, x]) => op === 'translate' && Math.abs(x - 345) < 1e-6),
      'numeric keyframe edit immediately updates Stage preview',
    );

    // 6. Opening interactive paint overlay hides Stage preview; closing restores it
    studio.patchInspector.openMaskEditor();
    assert.equal(studio.stageMaskPreview.hidden, true);
    studio.patchInspector.closeMaskEditor({ restoreFocus: false });
    assert.equal(studio.stageMaskPreview.hidden, false);

    // 7. Past out_frame (frame 40) -> hidden
    video.currentTime = 40 / 24;
    studio.syncPlayhead(video);
    assert.equal(studio.stageMaskPreview.hidden, true);

    // 8. Request-ticket guard: stale async Image load does not overwrite newer state
    studio._stageMaskImageCache.clear();
    deferImages = true;
    video.currentTime = 15 / 24;
    studio.syncPlayhead(video);
    assert.equal(pendingImages.length, 1);
    const staleImg = pendingImages[0];
    // Move outside patch range before stale image resolves
    video.currentTime = 45 / 24;
    studio.syncPlayhead(video);
    assert.equal(studio.stageMaskPreview.hidden, true);
    staleImg.onload?.();
    assert.equal(studio.stageMaskPreview.hidden, true, 'stale async Image load must not unhide preview');
  } finally {
    globalThis.Image = origImage;
    globalThis.matchMedia = origMatchMedia;
    globalThis.MutationObserver = origMutationObserver;
    globalThis.ResizeObserver = origResizeObserver;
    globalThis.innerWidth = origInnerWidth;
    globalThis.innerHeight = origInnerHeight;
  }
});

test('PatchInspector closeMaskEditor ordering and keyframe switch/rename/remove sync while painting', async () => {
  setupDomWithCanvas();
  const { PatchInspector } = await import('../../web/h3c_patch_inspector.mjs');

  const stageEl = document.createElement('div');
  stageEl.classList.add('h3cx-stage');
  document.body.append(stageEl);

  const patch = {
    id: 'p_sync',
    kind: 'ai_chunk',
    in_frame: 0,
    out_frame: 50,
    prompt: 'Sync',
    audio_mode: 'keep_original',
    bypass: false,
    spatial_mask: {
      file: { filename: 'base.png', subfolder: 'h3_previews', type: 'output' },
      feather_px: 8,
      invert: false,
      keyframes: [
        { frame: 10, tx: 5, ty: 0, sx: 1, sy: 1, rot_deg: 0 },
        { frame: 30, tx: 20, ty: 0, sx: 1, sy: 1, rot_deg: 0 },
      ],
    },
  };
  const clip = { id: 'b1', frames: 60, patches: [patch] };
  const state = { version: 1, prompt: '', boxes: [clip] };
  const editor = {
    state, status: {}, readOnly: [], playheadFrame: 10,
    host: { viewUrl: (f) => `/view?filename=${f.filename}`, connected: () => true, context: () => 39, runningBox: () => null },
    commit: () => {}, sync: () => {},
  };
  const callOrder = [];
  const studio = {
    stage: stageEl,
    editor,
    currentPlayheadFrame: () => 10,
    refresh: () => {},
    seekClipLocalFrame: (boxId, frame) => { callOrder.push(`seek:${boxId}:${frame}`); },
    setForceBaseTake: (enabled) => { callOrder.push(`forceBase:${enabled}`); },
    syncStageMaskPreview: () => { callOrder.push('syncPreview'); },
  };

  const inspector = new PatchInspector({ editor, studio });
  document.body.append(inspector.root);
  inspector.show('b1', 'p_sync');

  // Paint keyframe f10 -> seeks to 10 after setForceBaseTake(true)
  inspector.paintMaskKeyframe(10);
  assert.equal(inspector._maskSaveTargetFrame, 10);
  assert.equal(inspector._maskSaveOverlayBtn.textContent, 'Save mask (f10)');
  assert.ok(callOrder.includes('forceBase:true'));
  assert.ok(callOrder.includes('seek:b1:10'));

  // Add a stroke then switch keyframe to f30 -> target updates, strokes clear, button updates, seeks to 30
  inspector._maskStrokes.push({ tool: 'brush', radius: 10, points: [{ x: 10, y: 10 }] });
  inspector.selectMaskKeyframe(30);
  assert.equal(inspector._maskSaveTargetFrame, 30);
  assert.equal(inspector._maskSaveOverlayBtn.textContent, 'Save mask (f30)');
  assert.equal(inspector._maskStrokes.length, 0, 'lingering strokes cleared on keyframe switch');
  assert.equal(callOrder.at(-2), 'seek:b1:30');

  // Rename keyframe f30 -> f35 -> target & button update to f35
  inspector._updateMaskKeyframeField('frame', '35', inspector.maskKfFrameInput);
  assert.equal(inspector._maskSaveTargetFrame, 35);
  assert.equal(inspector._maskSaveOverlayBtn.textContent, 'Save mask (f35)');

  // Remove keyframe f35 -> target falls back to remaining f10 and strokes clear
  inspector._maskStrokes.push({ tool: 'brush', radius: 10, points: [{ x: 20, y: 20 }] });
  inspector.removeMaskKeyframe(35);
  assert.equal(inspector._maskSaveTargetFrame, 10);
  assert.equal(inspector._maskSaveOverlayBtn.textContent, 'Save mask (f10)');
  assert.equal(inspector._maskStrokes.length, 0);

  // Remove last keyframe f10 -> target resets to null (base mask) and button says 'Save mask'
  inspector.removeMaskKeyframe(10);
  assert.equal(inspector._maskSaveTargetFrame, null);
  assert.equal(inspector._maskSaveOverlayBtn.textContent, 'Save mask');

  // closeMaskEditor calls setForceBaseTake(false) BEFORE syncStageMaskPreview()
  callOrder.length = 0;
  inspector.closeMaskEditor({ restoreFocus: false });
  const forceIdx = callOrder.indexOf('forceBase:false');
  const syncIdx = callOrder.indexOf('syncPreview');
  assert.ok(forceIdx >= 0 && syncIdx > forceIdx, `expected forceBase:false before syncPreview, got ${JSON.stringify(callOrder)}`);
});

test('Studio Stage mask preview enforces trimmed clip bounds, raw take localFrame, view/live exclusions, SequencePlayer slot & alignment, cache bounds/clear, and Expanded Timeline transitions', async () => {
  setupDomWithCanvas();
  const origMatchMedia = globalThis.matchMedia;
  const origMutationObserver = globalThis.MutationObserver;
  const origResizeObserver = globalThis.ResizeObserver;
  const origInnerWidth = globalThis.innerWidth;
  const origInnerHeight = globalThis.innerHeight;
  globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  globalThis.ResizeObserver = class { observe() {} disconnect() {} };
  globalThis.innerWidth = 1280;
  globalThis.innerHeight = 800;
  const { Studio } = await import('../../web/h3c_studio.mjs');

  const origImage = globalThis.Image;
  const pendingImages = [];
  let deferImages = false;
  globalThis.Image = class TrackedImage {
    set src(v) {
      this._src = v;
      if (deferImages) pendingImages.push(this);
      else this.onload?.();
    }
    get src() { return this._src; }
  };

  try {
    const patch = {
      id: 'p1',
      kind: 'ai_chunk',
      in_frame: 0,
      out_frame: 50,
      prompt: 'Trimmed clip patch',
      audio_mode: 'keep_original',
      bypass: false,
      spatial_mask: {
        file: { filename: 'base.png', subfolder: 'h3_previews', type: 'output' },
        feather_px: 8,
        invert: false,
      },
    };
    // Clip 1: 60 frames trimmed to [10, 40) => visibleFrames = 30, clipStart = 0
    // Clip 2: 60 frames => clipStart = 30
    const clip1 = { id: 'b1', frames: 60, trim_in: 10, trim_out: 40, patches: [patch] };
    const clip2 = { id: 'b2', frames: 60, patches: [] };
    const state = { version: 1, prompt: '', boxes: [clip1, clip2], settings: { width: 640, height: 360 } };

    let playheadFrame = 0;
    const editor = {
      state,
      status: {},
      statusOf: () => ({}),
      readOnly: [],
      selected: 0,
      get playheadFrame() { return playheadFrame; },
      setPlayhead(f) { playheadFrame = f; this.onPlayheadChange?.(); },
      box: () => clip1,
      setLaneView: () => {},
      renderTrack: () => {},
      renderHint: () => {},
      renderPanelInfo: () => {},
      flushHiddenViews: () => {},
      regions: () => ({}),
      host: {
        viewUrl: (f) => `/view?filename=${f.filename}`,
        timelineSize: () => [640, 360],
        connected: () => true,
        context: () => 39,
        runningBox: () => null,
      },
      commit: () => {},
      sync: () => {},
    };

    const studio = new Studio();
    studio.root.hidden = false;
    studio.host = {
      editor,
      title: () => 'Test Project',
      viewUrl: editor.host.viewUrl,
      timelineSize: editor.host.timelineSize,
      watch: () => ({ running: false, preview: null }),
    };
    studio.refreshPlayer = () => {};
    studio.refreshNativeStory = () => {};
    studio.refreshCheckpoints = () => {};
    studio.refresh = () => {};
    studio.inspectorTarget = { kind: 'patch', boxId: 'b1', patchId: 'p1' };
    studio.view = 'full';

    // 1. Trimmed clip in full view must NOT bleed onto clip 2 at globalFrame = 30 (clipStart=0, visible=30)
    const fullVideo = document.createElement('video');
    fullVideo.videoWidth = 640;
    fullVideo.videoHeight = 360;
    fullVideo.dataset.view = 'full';
    studio.screen.replaceChildren(fullVideo);
    playheadFrame = 29;
    studio.syncStageMaskPreview();
    assert.equal(studio.stageMaskPreview.hidden, false, 'visible on last visible frame of trimmed clip 1');
    playheadFrame = 30;
    studio.syncStageMaskPreview();
    assert.equal(studio.stageMaskPreview.hidden, true, 'must hide at clip 2 start instead of bleeding');

    // 2. Unstacked raw take uses clipLocalFrameFor(boxId) even before trim_in (raw frame 5 < trim_in 10)
    const rawVideo = document.createElement('video');
    rawVideo.videoWidth = 640;
    rawVideo.videoHeight = 360;
    rawVideo.dataset.view = 'take';
    rawVideo.dataset.box = 'b1';
    rawVideo.currentTime = 5 / 24;
    studio.view = 'take';
    studio.screen.replaceChildren(rawVideo);
    playheadFrame = 0;
    studio.syncStageMaskPreview();
    assert.equal(studio.stageMaskPreview.hidden, false, 'raw take frame 5 inside patch [0, 50) is visible');

    // Mismatched video.dataset.box in take view -> hidden
    rawVideo.dataset.box = 'b2';
    studio.syncStageMaskPreview();
    assert.equal(studio.stageMaskPreview.hidden, true, 'hidden when take video belongs to a different clip');
    rawVideo.dataset.box = 'b1';

    // 3. Excluded views and states: candidate, chosen.bridge, chosen.patch, .h3cx-live, moving, unrendered
    studio.view = 'candidate';
    studio.syncStageMaskPreview();
    assert.equal(studio.stageMaskPreview.hidden, true, 'hidden on candidate view');

    studio.view = 'chosen';
    rawVideo.dataset.view = 'chosen';
    studio.chosen = { box: 'b1', bridge: true };
    studio.syncStageMaskPreview();
    assert.equal(studio.stageMaskPreview.hidden, true, 'hidden on chosen bridge take');
    studio.chosen = { box: 'b1', patch: 'p1' };
    studio.syncStageMaskPreview();
    assert.equal(studio.stageMaskPreview.hidden, true, 'hidden on chosen patch take');
    studio.chosen = null;

    studio.view = 'take';
    rawVideo.dataset.view = 'take';
    const liveImg = document.createElement('img');
    liveImg.classList.add('h3cx-live');
    studio.screen.replaceChildren(liveImg);
    studio.syncStageMaskPreview();
    assert.equal(studio.stageMaskPreview.hidden, true, 'hidden on live preview img.h3cx-live');

    const unrenderedMsg = document.createElement('div');
    unrenderedMsg.textContent = 'Not rendered yet';
    studio.screen.replaceChildren(unrenderedMsg);
    studio.syncStageMaskPreview();
    assert.equal(studio.stageMaskPreview.hidden, true, 'hidden on unrendered message state');

    studio.screen.replaceChildren(rawVideo);
    studio.moving = true;
    studio.syncStageMaskPreview();
    assert.equal(studio.stageMaskPreview.hidden, true, 'hidden when moving');
    studio.moving = false;

    // 4. SequencePlayer: picks _activeSlot() (_slots[1]) and aligns canvas rect to .h3csp-stage
    const seqRoot = document.createElement('div');
    seqRoot.className = 'h3csp-root';
    const seqStage = document.createElement('div');
    seqStage.className = 'h3csp-stage';
    const slot0 = document.createElement('video');
    slot0.className = 'h3csp-video h3csp-standby';
    slot0.videoWidth = 640;
    slot0.videoHeight = 360;
    const slot1 = document.createElement('video');
    slot1.className = 'h3csp-video h3csp-active';
    slot1.videoWidth = 1080;
    slot1.videoHeight = 1920;
    seqStage.append(slot0, slot1);
    seqRoot.append(seqStage);
    studio.stage.getBoundingClientRect = () => ({ left: 10, top: 20, width: 800, height: 500 });
    seqStage.getBoundingClientRect = () => ({ left: 10, top: 20, width: 800, height: 460 });
    studio.sequencePlayer = { root: seqRoot, _stage: seqStage, _activeSlot: () => slot1 };
    studio.screen.replaceChildren(seqRoot);
    studio.view = 'full';
    playheadFrame = 15;
    studio.syncStageMaskPreview();
    assert.equal(studio.stageMaskPreview.hidden, false);
    assert.equal(studio.stageMaskPreview.width, 1080, 'uses active slot1 videoWidth');
    assert.equal(studio.stageMaskPreview.height, 1920, 'uses active slot1 videoHeight');
    assert.equal(studio.stageMaskPreview.style.height, '460px', 'aligned to .h3csp-stage height excluding controls');
    studio.sequencePlayer = null;

    // 5. Expanded Timeline transition & async img.onload race
    studio.screen.replaceChildren(rawVideo);
    studio.view = 'take';
    studio._stageMaskImageCache.clear();
    deferImages = true;
    studio.syncStageMaskPreview();
    assert.equal(pendingImages.length, 1);
    const racedImg = pendingImages.pop();
    studio.setTimelineExpanded(true);
    assert.equal(studio.stageMaskPreview.hidden, true, 'setTimelineExpanded(true) hides preview');
    racedImg.onload?.();
    assert.equal(studio.stageMaskPreview.hidden, true, 'img.onload does not unhide while timeline expanded');
    deferImages = false;
    studio._playerDirty = false;
    studio._inspectorDirty = false;
    studio.setTimelineExpanded(false);
    assert.equal(studio.stageMaskPreview.hidden, false, 'setTimelineExpanded(false) restores preview even when clean');

    // 6. _stageMaskImageCache LRU cap (<= 32) and cleared on onProjectSwitched / giveBack / close
    for (let i = 0; i < 40; i++) {
      studio._setStageMaskCache(`output::mask_${i}.png`, { src: `/view?filename=mask_${i}.png` });
    }
    assert.equal(studio._stageMaskImageCache.size, 32, 'cache capped at 32 entries');
    assert.equal(studio._stageMaskImageCache.has('output::mask_0.png'), false, 'oldest entry evicted');
    assert.equal(studio._stageMaskImageCache.has('output::mask_39.png'), true, 'newest entry retained');

    studio.onProjectSwitched();
    assert.equal(studio._stageMaskImageCache.size, 0, 'onProjectSwitched clears mask image cache');

    studio._setStageMaskCache('output::again.png', { src: '/view?filename=again.png' });
    studio.giveBack();
    assert.equal(studio._stageMaskImageCache.size, 0, 'giveBack clears mask image cache');
  } finally {
    globalThis.Image = origImage;
    globalThis.matchMedia = origMatchMedia;
    globalThis.MutationObserver = origMutationObserver;
    globalThis.ResizeObserver = origResizeObserver;
    globalThis.innerWidth = origInnerWidth;
    globalThis.innerHeight = origInnerHeight;
  }
});

test('continuing to paint, re-save, transform, or clear after saving a painted keyframe override rebases cleanly without snapping or double-drawing', async () => {
  setupDomWithCanvas();
  const { PatchInspector } = await import('../../web/h3c_patch_inspector.mjs');

  const stageEl = document.createElement('div');
  stageEl.classList.add('h3cx-stage');
  const video = document.createElement('video');
  video.videoWidth = 640;
  video.videoHeight = 360;
  stageEl.append(video);
  document.body.append(stageEl);

  const patch = {
    id: 'p_kf_rebase',
    kind: 'ai_chunk',
    in_frame: 0,
    out_frame: 40,
    prompt: 'Keyframe paint rebase test',
    audio_mode: 'keep_original',
    bypass: false,
    spatial_mask: {
      file: { filename: 'base_mask.png', subfolder: 'h3_previews', type: 'output' },
      feather_px: 8,
      invert: false,
      keyframes: [
        { frame: 15, tx: 24, ty: -12, sx: 1.3, sy: 0.9, rot_deg: 20 },
      ],
    },
  };
  const clip = { id: 'b1', frames: 60, patches: [patch] };
  const state = { version: 1, prompt: '', boxes: [clip], settings: { width: 640, height: 360 } };

  let uploadCount = 0;
  const editor = {
    state,
    status: {},
    readOnly: [],
    playheadFrame: 15,
    host: {
      viewUrl: (f) => `/view?filename=${f.filename}`,
      connected: () => true,
      context: () => 39,
      runningBox: () => null,
      uploadPatchMask: async () => {
        uploadCount += 1;
        return { filename: `painted_kf_${uploadCount}.png`, subfolder: 'h3_previews', type: 'output' };
      },
    },
    commit: () => {},
    sync: () => {},
    _isPatchStale: () => false,
  };
  const studio = {
    stage: stageEl,
    editor,
    currentPlayheadFrame: () => 15,
    seekClipLocalFrame: () => {},
    setForceBaseTake: () => {},
    syncStageMaskPreview: () => {},
    refresh: () => {},
  };

  const inspector = new PatchInspector({ editor, studio });
  document.body.append(inspector.root);
  inspector.show('b1', 'p_kf_rebase');

  // Open keyframe paint for f15: both overlay and inspector Save buttons show target frame
  inspector.paintMaskKeyframe(15);
  assert.equal(inspector._maskOpen, true);
  assert.equal(inspector._maskSaveOverlayBtn.textContent, 'Save mask (f15)');
  assert.equal(inspector.maskSaveBtn.textContent, 'Save mask (f15)');
  const initialBaseImg = inspector._maskBaseImage;
  assert.ok(initialBaseImg, 'base image loaded');
  assert.equal(inspector._maskBaseTransform?.tx, 24);

  // First stroke + first save
  inspector.applyMaskRectPercent(10, 10, 20, 20);
  assert.equal(inspector._maskStrokes.length, 1);
  const firstUpload = await inspector.saveSpatialMask();
  assert.equal(firstUpload.filename, 'painted_kf_1.png');
  assert.equal(clip.patches[0].spatial_mask.keyframes[0].file.filename, 'painted_kf_1.png');
  assert.equal(clip.patches[0].spatial_mask.keyframes[0].tx, 0);
  assert.equal(clip.patches[0].spatial_mask.keyframes[0].rot_deg, 0);
  assert.equal(inspector._maskOpen, true, 'editor remains open after save');
  assert.equal(inspector._maskStrokes.length, 0, 'baked strokes are cleared after save');
  assert.equal(inspector._maskBaseTransform, null, 'base transform reset to identity after save');
  assert.notEqual(inspector._maskBaseImage, initialBaseImg, 'base image rebased onto baked snapshot, not old base_mask.png');
  assert.equal(inspector._maskBaseFileKey, 'output:h3_previews:painted_kf_1.png');

  // Second stroke while editor remains open: draws baked snapshot with identity transform + only the 1 new stroke
  const snap1 = inspector._maskBaseImage;
  inspector._maskCanvasEl._ops.length = 0;
  inspector.applyMaskRectPercent(50, 50, 15, 15);
  assert.equal(inspector._maskStrokes.length, 1);
  const drawCallsAfterSecondStroke = inspector._maskCanvasEl._ops.filter((op) => op[0] === 'drawImage');
  assert.equal(drawCallsAfterSecondStroke.length, 1);
  assert.equal(drawCallsAfterSecondStroke[0][1], snap1, 'second stroke draws baked snapshot, not untransformed base_mask.png');
  assert.equal(
    inspector._maskCanvasEl._ops.filter((op) => op[0] === 'rotate').length,
    0,
    'baked snapshot is drawn at identity without snapping back or rotating',
  );

  // Second save rebases onto a new snapshot for painted_kf_2.png
  const secondUpload = await inspector.saveSpatialMask();
  assert.equal(secondUpload.filename, 'painted_kf_2.png');
  assert.equal(clip.patches[0].spatial_mask.keyframes[0].file.filename, 'painted_kf_2.png');
  assert.equal(inspector._maskStrokes.length, 0);
  assert.equal(inspector._maskBaseFileKey, 'output:h3_previews:painted_kf_2.png');
  const snap2 = inspector._maskBaseImage;
  assert.notEqual(snap2, snap1);

  // Adjusting tx while editor is still open transforms snap2 directly with 0 stale strokes
  inspector._maskCanvasEl._ops.length = 0;
  inspector.maskKfTxInput.value = '18';
  inspector.maskKfTxInput.dispatchEvent({ type: 'change', target: inspector.maskKfTxInput });
  assert.equal(clip.patches[0].spatial_mask.keyframes[0].tx, 18);
  assert.equal(inspector._maskStrokes.length, 0, 'no stale strokes double-drawn under transformed override');
  assert.equal(inspector._maskBaseImage, snap2, 'keeps baked snapshot without blanking');
  assert.equal(inspector._maskBaseTransform?.tx, 18);
  const drawAfterTx = inspector._maskCanvasEl._ops.filter((op) => op[0] === 'drawImage');
  assert.equal(drawAfterTx.length, 1);
  assert.equal(drawAfterTx[0][1], snap2);
  const translates = inspector._maskCanvasEl._ops.filter((op) => op[0] === 'translate');
  assert.ok(translates.some((op) => op[1] === 320 + 18 && op[2] === 180), 'applies updated tx=18 around center');

  // Clearing spatial mask mid-keyframe-paint resets _maskSaveTargetFrame and both Save button labels
  inspector.clearSpatialMask({ commit: true });
  assert.equal(inspector._maskSaveTargetFrame, null);
  assert.equal(inspector._maskSaveOverlayBtn.textContent, 'Save mask');
  assert.equal(inspector.maskSaveBtn.textContent, 'Save mask');
});

test('Studio Stage mask preview stays responsive on single-video takes, re-aligns on stage/window resize for SequencePlayer, and ignores stale cache loads', async () => {
  setupDomWithCanvas();
  const origMatchMedia = globalThis.matchMedia;
  const origMutationObserver = globalThis.MutationObserver;
  const origResizeObserver = globalThis.ResizeObserver;
  const origInnerWidth = globalThis.innerWidth;
  const origInnerHeight = globalThis.innerHeight;
  const origAddEventListener = globalThis.addEventListener;
  const origRemoveEventListener = globalThis.removeEventListener;
  const resizeCallbacks = [];
  const windowListeners = new Map();
  globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  globalThis.ResizeObserver = class {
    constructor(cb) { this._cb = cb; }
    observe(target) { resizeCallbacks.push({ target, cb: this._cb }); }
    disconnect() {}
  };
  globalThis.addEventListener = (type, fn) => {
    if (!windowListeners.has(type)) windowListeners.set(type, new Set());
    windowListeners.get(type).add(fn);
  };
  globalThis.removeEventListener = (type, fn) => {
    windowListeners.get(type)?.delete(fn);
  };
  globalThis.innerWidth = 1280;
  globalThis.innerHeight = 800;
  const { Studio } = await import('../../web/h3c_studio.mjs');

  const origImage = globalThis.Image;
  const pendingImages = [];
  let deferImages = false;
  globalThis.Image = class TrackedImage {
    set src(v) {
      this._src = v;
      if (deferImages) pendingImages.push(this);
      else this.onload?.();
    }
    get src() { return this._src; }
  };

  try {
    const patch = {
      id: 'p1',
      kind: 'ai_chunk',
      in_frame: 0,
      out_frame: 40,
      prompt: 'Resize alignment test',
      audio_mode: 'keep_original',
      bypass: false,
      spatial_mask: {
        file: { filename: 'resize_mask.png', subfolder: 'h3_previews', type: 'output' },
        feather_px: 4,
        invert: false,
      },
    };
    const clip = { id: 'b1', frames: 60, patches: [patch] };
    const state = { version: 1, prompt: '', boxes: [clip], settings: { width: 640, height: 360 } };
    const editor = {
      state,
      status: {},
      statusOf: () => ({}),
      readOnly: [],
      selected: 0,
      playheadFrame: 10,
      box: () => clip,
      setLaneView: () => {},
      renderTrack: () => {},
      renderHint: () => {},
      renderPanelInfo: () => {},
      flushHiddenViews: () => {},
      regions: () => ({}),
      host: {
        viewUrl: (f) => `/view?filename=${f.filename}`,
        timelineSize: () => [640, 360],
        connected: () => true,
        context: () => 39,
        runningBox: () => null,
      },
      commit: () => {},
      sync: () => {},
    };

    const studio = new Studio();
    studio.root.hidden = false;
    studio.host = {
      editor,
      title: () => 'Test Project',
      viewUrl: editor.host.viewUrl,
      timelineSize: editor.host.timelineSize,
      watch: () => ({ running: false, preview: null }),
    };
    studio.inspectorTarget = { kind: 'patch', boxId: 'b1', patchId: 'p1' };

    // 1. SequencePlayer alignment subtracts stage clientLeft/clientTop border offsets and re-aligns on stage/window resize
    const seqRoot = document.createElement('div');
    seqRoot.className = 'h3csp-root';
    const seqStage = document.createElement('div');
    seqStage.className = 'h3csp-stage';
    const slot0 = document.createElement('video');
    slot0.className = 'h3csp-video h3csp-active';
    slot0.videoWidth = 640;
    slot0.videoHeight = 360;
    seqStage.append(slot0);
    seqRoot.append(seqStage);

    let stageRect = { left: 10, top: 20, width: 802, height: 502 };
    let seqStageRect = { left: 11, top: 21, width: 800, height: 460 };
    studio.stage.clientLeft = 1;
    studio.stage.clientTop = 1;
    studio.stage.getBoundingClientRect = () => stageRect;
    seqStage.getBoundingClientRect = () => seqStageRect;
    studio.sequencePlayer = { root: seqRoot, _stage: seqStage, _activeSlot: () => slot0 };
    studio.screen.replaceChildren(seqRoot);
    studio.view = 'full';
    studio.syncStageMaskPreview();

    assert.equal(studio.stageMaskPreview.hidden, false);
    assert.equal(studio.stageMaskPreview.style.left, '0px', 'subtracts 1px stage clientLeft border');
    assert.equal(studio.stageMaskPreview.style.top, '0px', 'subtracts 1px stage clientTop border');
    assert.equal(studio.stageMaskPreview.style.width, '800px');
    assert.equal(studio.stageMaskPreview.style.height, '460px');

    // Simulate splitter / sidebar resize -> ResizeObserver fires on studio.stage
    stageRect = { left: 10, top: 20, width: 602, height: 422 };
    seqStageRect = { left: 11, top: 21, width: 600, height: 380 };
    const stageObs = resizeCallbacks.find((entry) => entry.target === studio.stage);
    assert.ok(stageObs, 'ResizeObserver observes studio.stage');
    stageObs.cb();
    assert.equal(studio.stageMaskPreview.style.left, '0px');
    assert.equal(studio.stageMaskPreview.style.top, '0px');
    assert.equal(studio.stageMaskPreview.style.width, '600px', 're-aligned width on stage ResizeObserver');
    assert.equal(studio.stageMaskPreview.style.height, '380px', 're-aligned height on stage ResizeObserver');

    // Simulate window resize fallback
    stageRect = { left: 10, top: 20, width: 1002, height: 602 };
    seqStageRect = { left: 11, top: 21, width: 1000, height: 560 };
    for (const fn of windowListeners.get('resize') ?? []) fn();
    assert.equal(studio.stageMaskPreview.style.width, '1000px', 're-aligned width on window resize');
    assert.equal(studio.stageMaskPreview.style.height, '560px', 're-aligned height on window resize');

    // 2. Switching to single-video take clears inline geometry so CSS inset:0; width:100%; height:100% stays responsive
    studio.sequencePlayer = null;
    const rawVideo = document.createElement('video');
    rawVideo.videoWidth = 640;
    rawVideo.videoHeight = 360;
    rawVideo.dataset.view = 'take';
    rawVideo.dataset.box = 'b1';
    rawVideo.currentTime = 10 / 24;
    studio.view = 'take';
    studio.screen.replaceChildren(rawVideo);
    studio.syncStageMaskPreview();
    assert.equal(studio.stageMaskPreview.hidden, false);
    assert.equal(studio.stageMaskPreview.style.left, '');
    assert.equal(studio.stageMaskPreview.style.top, '');
    assert.equal(studio.stageMaskPreview.style.right, '');
    assert.equal(studio.stageMaskPreview.style.bottom, '');
    assert.equal(studio.stageMaskPreview.style.width, '');
    assert.equal(studio.stageMaskPreview.style.height, '');

    // 3. Stale img.onload after giveBack() does NOT re-populate _stageMaskImageCache
    studio._stageMaskImageCache.clear();
    deferImages = true;
    studio.syncStageMaskPreview();
    assert.equal(pendingImages.length, 1);
    const staleImg = pendingImages.pop();
    studio.giveBack();
    assert.equal(studio._stageMaskImageCache.size, 0);
    staleImg.onload?.();
    assert.equal(studio._stageMaskImageCache.size, 0, 'stale img.onload must not cache after giveBack');
  } finally {
    globalThis.Image = origImage;
    globalThis.matchMedia = origMatchMedia;
    globalThis.MutationObserver = origMutationObserver;
    globalThis.ResizeObserver = origResizeObserver;
    globalThis.innerWidth = origInnerWidth;
    globalThis.innerHeight = origInnerHeight;
    globalThis.addEventListener = origAddEventListener;
    globalThis.removeEventListener = origRemoveEventListener;
  }
});

test('overlapping active spatial-mask patches coexist across addPatch, updatePatch, and togglePatchBypass while full-frame and audio conflicts remain strict', async () => {
  const model = await import('../../web/h3c_timeline_model.mjs');
  const state = model.normalize({
    version: 1,
    prompt: '',
    boxes: [{ id: 'b1', frames: 124, prompt: 'Two-region edit.', seed: 1, cut: true }],
  });

  const maskA = {
    file: { filename: 'mask_a.png', subfolder: 'h3_previews', type: 'output' },
    feather_px: 8,
    invert: false,
  };
  const maskB = {
    file: { filename: 'mask_b.png', subfolder: 'h3_previews', type: 'output' },
    feather_px: 12,
    invert: false,
  };

  // 1. Adding two overlapping active spatial-mask patches keeps both active in box.patches order.
  const idA = model.addPatch(state, 0, {
    id: 'm1',
    kind: 'ai_chunk',
    in_frame: 10,
    out_frame: 60,
    audio_mode: 'keep_original',
    spatial_mask: maskA,
  });
  const idB = model.addPatch(state, 0, {
    id: 'm2',
    kind: 'keyframe_chunk',
    in_frame: 20,
    out_frame: 70,
    audio_mode: 'keep_original',
    spatial_mask: maskB,
  });
  assert.equal(idA, 'm1');
  assert.equal(idB, 'm2');
  assert.equal(state.boxes[0].patches[0].bypass, false);
  assert.equal(state.boxes[0].patches[1].bypass, false);

  // 2. Bypassing and un-bypassing one masked patch does NOT auto-bypass the other overlapping masked patch.
  model.togglePatchBypass(state, 0, 'm2', true);
  assert.equal(state.boxes[0].patches[1].bypass, true);
  const unbypassMaskRes = model.togglePatchBypass(state, 0, 'm2', false);
  assert.equal(unbypassMaskRes.bypass, false);
  assert.deepEqual(unbypassMaskRes.autoBypassed, []);
  assert.equal(state.boxes[0].patches[0].bypass, false);
  assert.equal(state.boxes[0].patches[1].bypass, false);

  // 3. Updating a masked patch span while overlapping another masked patch succeeds without bypassing either.
  model.updatePatch(state, 0, 'm2', { in_frame: 15, out_frame: 65 });
  assert.equal(state.boxes[0].patches[0].bypass, false);
  assert.equal(state.boxes[0].patches[1].bypass, false);

  // 4. Clearing spatial_mask on an active overlapping patch triggers a video-channel conflict.
  assert.throws(
    () => model.updatePatch(state, 0, 'm2', { spatial_mask: null }),
    (err) => /video channel/i.test(err.message) && Array.isArray(err.channels) && err.channels.includes('video'),
  );

  // 5. Adding an overlapping full-frame video patch conflicts on the video channel unless bypassOverlapping is set.
  assert.throws(
    () => model.addPatch(state, 0, { id: 'full1', kind: 'ai_chunk', in_frame: 30, out_frame: 50 }),
    (err) => /video channel/i.test(err.message) && Array.isArray(err.conflicts) && err.conflicts.length === 2,
  );
  model.addPatch(state, 0, { id: 'full1', kind: 'ai_chunk', in_frame: 30, out_frame: 50, bypass: true });
  assert.equal(state.boxes[0].patches[0].bypass, false);
  assert.equal(state.boxes[0].patches[1].bypass, false);

  // Un-bypassing the full-frame patch auto-bypasses both overlapping masked patches.
  const fullToggle = model.togglePatchBypass(state, 0, 'full1', false);
  assert.deepEqual(fullToggle.autoBypassed, ['m1', 'm2']);
  assert.equal(state.boxes[0].patches[0].bypass, true);
  assert.equal(state.boxes[0].patches[1].bypass, true);

  // Un-bypassing m1 auto-bypasses full1; then un-bypassing m2 keeps both m1 and m2 active.
  const m1Back = model.togglePatchBypass(state, 0, 'm1', false);
  assert.deepEqual(m1Back.autoBypassed, ['full1']);
  const m2Back = model.togglePatchBypass(state, 0, 'm2', false);
  assert.deepEqual(m2Back.autoBypassed, []);
  assert.equal(state.boxes[0].patches[0].bypass, false);
  assert.equal(state.boxes[0].patches[1].bypass, false);
  assert.equal(state.boxes[0].patches[2].bypass, true);

  // 6. Audio-channel non-overlap remains strict even when both patches have spatial_mask.
  model.updatePatch(state, 0, 'm1', { audio_mode: 'regenerate' });
  assert.throws(
    () => model.updatePatch(state, 0, 'm2', { audio_mode: 'regenerate' }),
    (err) => /audio channel/i.test(err.message) && !/video/i.test(err.message) && JSON.stringify(err.channels) === '["audio"]',
  );
  model.updatePatch(state, 0, 'm2', { audio_mode: 'regenerate' }, { bypassOverlapping: true });
  assert.equal(state.boxes[0].patches[0].bypass, true);
  assert.equal(state.boxes[0].patches[1].bypass, false);

  // Un-bypassing m1 auto-bypasses m2 because they conflict on the audio channel.
  const audioToggle = model.togglePatchBypass(state, 0, 'm1', false);
  assert.deepEqual(audioToggle.autoBypassed, ['m2']);
  assert.equal(state.boxes[0].patches[1].bypass, true);
});

test('Studio Stage mask preview memoizes layout, render key, clip span, hidden clears, and in-flight loads across 60Hz ticks', async () => {
  setupDomWithCanvas();
  const origMatchMedia = globalThis.matchMedia;
  const origMutationObserver = globalThis.MutationObserver;
  const origResizeObserver = globalThis.ResizeObserver;
  const origInnerWidth = globalThis.innerWidth;
  const origInnerHeight = globalThis.innerHeight;
  const origAddEventListener = globalThis.addEventListener;
  const origRemoveEventListener = globalThis.removeEventListener;
  const origImage = globalThis.Image;

  const observedTargets = [];
  const unobservedTargets = [];
  let disconnectedCount = 0;
  const windowListeners = new Map();
  globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  globalThis.ResizeObserver = class {
    constructor(cb) { this._cb = cb; }
    observe(target) { observedTargets.push({ target, cb: this._cb }); }
    unobserve(target) { unobservedTargets.push(target); }
    disconnect() { disconnectedCount += 1; }
  };
  globalThis.addEventListener = (type, fn) => {
    if (!windowListeners.has(type)) windowListeners.set(type, new Set());
    windowListeners.get(type).add(fn);
  };
  globalThis.removeEventListener = (type, fn) => {
    windowListeners.get(type)?.delete(fn);
  };
  globalThis.innerWidth = 1280;
  globalThis.innerHeight = 800;

  const { Studio } = await import('../../web/h3c_studio.mjs');
  const { visibleFrames } = await import('../../web/h3c_timeline_model.mjs');
  const tracks = await import('../../web/h3c_tracks.mjs');

  let deferImages = false;
  let imageInstantiations = 0;
  const pendingImages = [];
  globalThis.Image = class CountedImage {
    constructor() { imageInstantiations += 1; }
    set src(v) {
      this._src = v;
      if (deferImages) pendingImages.push(this);
      else this.onload?.();
    }
    get src() { return this._src; }
  };

  try {
    const patch = {
      id: 'p1',
      kind: 'ai_chunk',
      in_frame: 0,
      out_frame: 60,
      prompt: 'Memoized preview test',
      audio_mode: 'keep_original',
      bypass: false,
      spatial_mask: {
        file: { filename: 'memo_mask.png', subfolder: 'h3_previews', type: 'output' },
        feather_px: 8,
        invert: false,
        keyframes: [
          { frame: 0, tx: 0, ty: 0, sx: 1, sy: 1, rot_deg: 0 },
          { frame: 24, tx: 24, ty: 12, sx: 1.2, sy: 1.2, rot_deg: 12 },
        ],
      },
    };
    const clip0 = { id: 'b0', frames: 24, patches: [] };
    const clip1 = { id: 'b1', frames: 60, patches: [patch] };
    const state = { version: 1, prompt: '', boxes: [clip0, clip1], settings: { width: 640, height: 360 } };

    const clipStart = tracks.startFrame(state, 'b1', (item, i) => visibleFrames(state, i));
    let playheadFrame = clipStart;
    let currentTime = clipStart / 24;
    let findIndexCalls = 0;
    const origFindIndex = state.boxes.findIndex.bind(state.boxes);
    state.boxes.findIndex = (...args) => {
      findIndexCalls += 1;
      return origFindIndex(...args);
    };

    const editor = {
      state,
      editRevision: 1,
      status: {},
      statusOf: () => ({}),
      readOnly: [],
      selected: 1,
      get playheadFrame() { return playheadFrame; },
      setPlayhead(f) { playheadFrame = f; },
      box: () => clip1,
      host: {
        viewUrl: (f) => `/view?filename=${f.filename}`,
        timelineSize: () => [640, 360],
        connected: () => true,
        context: () => 39,
        runningBox: () => null,
      },
      commit: () => {},
      sync: () => {},
    };

    const studio = new Studio();
    studio.root.hidden = false;
    studio.host = {
      editor,
      title: () => 'Test Project',
      viewUrl: editor.host.viewUrl,
      timelineSize: editor.host.timelineSize,
      watch: () => ({ running: false, preview: null }),
    };

    const seqRoot = document.createElement('div');
    seqRoot.className = 'h3csp-root';
    const seqStage = document.createElement('div');
    seqStage.className = 'h3csp-stage';
    const slot0 = document.createElement('video');
    slot0.className = 'h3csp-video h3csp-active';
    slot0.videoWidth = 640;
    slot0.videoHeight = 360;
    seqStage.append(slot0);
    seqRoot.append(seqStage);

    let bcrCalls = 0;
    let stageRect = { left: 10, top: 20, width: 800, height: 500 };
    let seqStageRect = { left: 10, top: 20, width: 800, height: 460 };
    studio.stage.getBoundingClientRect = () => { bcrCalls += 1; return stageRect; };
    seqStage.getBoundingClientRect = () => { bcrCalls += 1; return seqStageRect; };

    let styleWrites = 0;
    const rawStyle = studio.stageMaskPreview.style;
    studio.stageMaskPreview.style = new Proxy(rawStyle, {
      set(target, prop, value) {
        styleWrites += 1;
        target[prop] = value;
        return true;
      },
    });

    let getContextCalls = 0;
    const origGetContext = studio.stageMaskPreview.getContext.bind(studio.stageMaskPreview);
    studio.stageMaskPreview.getContext = (...args) => {
      getContextCalls += 1;
      return origGetContext(...args);
    };

    const seqPlayer = {
      root: seqRoot,
      _stage: seqStage,
      _activeSlot: () => slot0,
      playlist: { segments: [] },
      get currentTime() { return currentTime; },
    };
    studio.sequencePlayer = seqPlayer;
    studio.screen.replaceChildren(seqRoot);
    studio.view = 'full';

    // 1. Inactive playback with hidden canvas executes 0 getContext('2d') and 0 clearRect calls
    studio.inspectorTarget = { kind: 'clip', box: 'b1' };
    studio.stageMaskPreview._ops.length = 0;
    getContextCalls = 0;
    for (let tick = 0; tick < 60; tick++) {
      currentTime = (clipStart + Math.floor((tick * 24) / 60)) / 24;
      studio.syncPlayhead(seqPlayer);
    }
    assert.equal(getContextCalls, 0, 'inactive playback skips getContext("2d") when canvas is already hidden');
    assert.equal(studio.stageMaskPreview._ops.length, 0, 'inactive playback skips clearRect when already hidden');

    // 2. Active animated 24fps playback at 60Hz: 0 steady getBoundingClientRect / style writes, <= 24 redraws, O(1) clip span cache
    studio.inspectorTarget = { kind: 'patch', boxId: 'b1', patchId: 'p1' };
    bcrCalls = 0;
    styleWrites = 0;
    getContextCalls = 0;
    findIndexCalls = 0;
    studio.stageMaskPreview._ops.length = 0;

    let steadyBcr = 0;
    let steadyStyle = 0;
    for (let tick = 0; tick < 60; tick++) {
      currentTime = (clipStart + Math.floor((tick * 24) / 60)) / 24;
      const b0 = bcrCalls;
      const s0 = styleWrites;
      studio.syncPlayhead(seqPlayer);
      if (tick > 0) {
        steadyBcr += bcrCalls - b0;
        steadyStyle += styleWrites - s0;
      }
    }
    assert.equal(bcrCalls, 2, 'initial layout measures stage and sequence stage once');
    assert.equal(steadyBcr, 0, '0 getBoundingClientRect calls per steady 60Hz tick');
    assert.equal(steadyStyle, 0, '0 canvas.style writes per steady 60Hz tick');
    const animatedDraws = studio.stageMaskPreview._ops.filter(([op]) => op === 'drawImage').length;
    assert.equal(animatedDraws, 24, 'at most 24 redraws per second for 24fps animated mask');
    assert.equal(findIndexCalls, 1, 'clip span cached for current editRevision and boxId');

    // Bumping editRevision invalidates clip span cache
    editor.editRevision = 2;
    studio.syncStageMaskPreview();
    assert.equal(findIndexCalls, 2, 'editRevision change invalidates clip span cache');

    // 3. ResizeObserver observes seqStage and dirties layout when seqStage resizes
    const seqObs = observedTargets.find((entry) => entry.target === seqStage);
    assert.ok(seqObs, 'ResizeObserver observes sequence stage element');
    seqStageRect = { left: 10, top: 20, width: 720, height: 405 };
    bcrCalls = 0;
    styleWrites = 0;
    seqObs.cb();
    assert.equal(bcrCalls, 2, 'sequence stage ResizeObserver re-measures layout');
    assert.equal(studio.stageMaskPreview.style.width, '720px');
    assert.equal(studio.stageMaskPreview.style.height, '405px');

    // 4. Render-key invalidation on keyframe and invert changes, and no-op when unchanged
    studio.stageMaskPreview._ops.length = 0;
    studio.syncStageMaskPreview();
    assert.equal(studio.stageMaskPreview._ops.length, 0, 'unchanged render key skips redraw');

    patch.spatial_mask.invert = true;
    studio.syncStageMaskPreview();
    assert.equal(
      studio.stageMaskPreview._ops.filter(([op]) => op === 'drawImage').length,
      1,
      'toggling invert invalidates render key and redraws',
    );

    studio.stageMaskPreview._ops.length = 0;
    patch.spatial_mask.keyframes[1].rot_deg = 25;
    studio.syncStageMaskPreview();
    assert.equal(
      studio.stageMaskPreview._ops.filter(([op]) => op === 'drawImage').length,
      1,
      'changing keyframe rot_deg invalidates render key and redraws',
    );

    // 5. Slow-load in-flight deduplication over 10 ticks: 1 Image, 0 canceled loads, 1 draw with latest frame on onload
    studio._clearStageMaskImageCache();
    assert.equal(studio._stageMaskInFlight.size, 0);
    assert.equal(studio._stageMaskLastRenderKey, null);
    assert.equal(studio._stageMaskLayoutDirty, true);
    studio._hideStageMaskPreview();

    deferImages = true;
    imageInstantiations = 0;
    pendingImages.length = 0;
    studio.stageMaskPreview._ops.length = 0;
    const ticketBeforeSlow = studio._stageMaskLoadTicket;
    for (let tick = 0; tick < 10; tick++) {
      currentTime = (clipStart + Math.floor((tick * 24) / 60)) / 24;
      studio.syncPlayhead(seqPlayer);
    }
    assert.equal(imageInstantiations, 1, 'slow load across 10 ticks instantiates exactly 1 Image');
    assert.equal(pendingImages.length, 1, 'only 1 in-flight Image pending');
    assert.equal(studio._stageMaskLoadTicket, ticketBeforeSlow + 1, 'ticket incremented once without restarting');

    pendingImages[0].onload?.();
    assert.equal(studio.stageMaskPreview.hidden, false, 'preview unhides when slow load completes');
    assert.equal(
      studio.stageMaskPreview._ops.filter(([op]) => op === 'drawImage').length,
      1,
      'single draw executes when onload fires',
    );

    // 6. Teardown disconnects ResizeObserver and removes window resize listener
    const resizeHandler = studio._onStageMaskPreviewResize;
    assert.equal(windowListeners.get('resize')?.has(resizeHandler), true, 'window resize listener registered');
    studio.root.hidden = true;
    studio.destroy();
    assert.ok(disconnectedCount >= 1, 'Studio.destroy disconnects ResizeObserver');
    assert.equal(windowListeners.get('resize')?.has(resizeHandler), false, 'Studio.destroy removes stage mask window resize listener');
    assert.equal(studio._onStageMaskPreviewResize, null, 'Studio.destroy nulls resize handler reference');
  } finally {
    globalThis.Image = origImage;
    globalThis.matchMedia = origMatchMedia;
    globalThis.MutationObserver = origMutationObserver;
    globalThis.ResizeObserver = origResizeObserver;
    globalThis.innerWidth = origInnerWidth;
    globalThis.innerHeight = origInnerHeight;
    globalThis.addEventListener = origAddEventListener;
    globalThis.removeEventListener = origRemoveEventListener;
  }
});

test('Studio Stage mask preview handles onerror/onabort retry cleanup, slow-load latest transform, missing ResizeObserver, and hidden destroy()', async () => {
  setupDomWithCanvas();
  const origMatchMedia = globalThis.matchMedia;
  const origMutationObserver = globalThis.MutationObserver;
  const origResizeObserver = globalThis.ResizeObserver;
  const origInnerWidth = globalThis.innerWidth;
  const origInnerHeight = globalThis.innerHeight;
  const origAddEventListener = globalThis.addEventListener;
  const origRemoveEventListener = globalThis.removeEventListener;
  const origImage = globalThis.Image;

  const windowListeners = new Map();
  globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  globalThis.ResizeObserver = undefined;
  globalThis.addEventListener = (type, fn) => {
    if (!windowListeners.has(type)) windowListeners.set(type, new Set());
    windowListeners.get(type).add(fn);
  };
  globalThis.removeEventListener = (type, fn) => {
    windowListeners.get(type)?.delete(fn);
  };
  globalThis.innerWidth = 1280;
  globalThis.innerHeight = 800;

  const { Studio } = await import('../../web/h3c_studio.mjs');

  let imageMode = 'defer'; // 'defer' | 'throw'
  let imageInstantiations = 0;
  const pendingImages = [];
  globalThis.Image = class ControlledImage {
    constructor() { imageInstantiations += 1; }
    set src(v) {
      this._src = v;
      if (imageMode === 'throw') throw new Error('blocked image url');
      pendingImages.push(this);
    }
    get src() { return this._src; }
  };

  try {
    const patch = {
      id: 'p1',
      kind: 'ai_chunk',
      in_frame: 0,
      out_frame: 60,
      prompt: 'Edge-case preview test',
      audio_mode: 'keep_original',
      bypass: false,
      spatial_mask: {
        file: { filename: 'edge_mask.png', subfolder: 'h3_previews', type: 'output' },
        feather_px: 4,
        invert: false,
        keyframes: [
          { frame: 0, tx: 0, ty: 0, sx: 1, sy: 1, rot_deg: 0 },
          { frame: 24, tx: 48, ty: -24, sx: 1.5, sy: 1.5, rot_deg: 24 },
        ],
      },
    };
    const clip = { id: 'b1', frames: 60, patches: [patch] };
    const state = { version: 1, prompt: '', boxes: [clip], settings: { width: 640, height: 360 } };
    let playheadFrame = 0;
    const editor = {
      state,
      editRevision: 1,
      status: {},
      statusOf: () => ({}),
      readOnly: [],
      selected: 0,
      get playheadFrame() { return playheadFrame; },
      setPlayhead(f) { playheadFrame = f; },
      box: () => clip,
      setLaneView: () => {},
      renderTrack: () => {},
      renderHint: () => {},
      renderPanelInfo: () => {},
      flushHiddenViews: () => {},
      regions: () => ({}),
      host: {
        viewUrl: (f) => `/view?filename=${f.filename}`,
        timelineSize: () => [640, 360],
        connected: () => true,
        context: () => 39,
        runningBox: () => null,
      },
      commit: () => {},
      sync: () => {},
    };

    const studio = new Studio();
    assert.equal(studio._stageMaskResizeObserver ?? null, null, 'no ResizeObserver when unavailable');
    studio.root.hidden = false;
    studio.host = {
      editor,
      title: () => 'Test Project',
      viewUrl: editor.host.viewUrl,
      timelineSize: editor.host.timelineSize,
      watch: () => ({ running: false, preview: null }),
    };
    studio.inspectorTarget = { kind: 'patch', boxId: 'b1', patchId: 'p1' };

    const seqRoot = document.createElement('div');
    seqRoot.className = 'h3csp-root';
    const seqStage = document.createElement('div');
    seqStage.className = 'h3csp-stage';
    const slot0 = document.createElement('video');
    slot0.className = 'h3csp-video h3csp-active';
    slot0.videoWidth = 640;
    slot0.videoHeight = 360;
    seqStage.append(slot0);
    seqRoot.append(seqStage);

    let stageRect = { left: 10, top: 20, width: 800, height: 500 };
    let seqStageRect = { left: 10, top: 20, width: 800, height: 460 };
    studio.stage.getBoundingClientRect = () => stageRect;
    seqStage.getBoundingClientRect = () => seqStageRect;
    studio.sequencePlayer = { root: seqRoot, _stage: seqStage, _activeSlot: () => slot0 };
    studio.screen.replaceChildren(seqRoot);
    studio.view = 'full';

    // 1. onerror, onabort, and synchronous img.src throw all clear _stageMaskInFlight and allow retry
    studio.syncStageMaskPreview();
    assert.equal(imageInstantiations, 1);
    assert.equal(studio._stageMaskInFlight.size, 1);
    const errImg = pendingImages.pop();
    errImg.onerror?.();
    assert.equal(studio._stageMaskInFlight.size, 0, 'onerror removes entry from _stageMaskInFlight');
    assert.equal(studio._stageMaskPendingRequest, null, 'onerror clears pending request');
    assert.equal(studio.stageMaskPreview.hidden, true, 'onerror keeps preview hidden');

    studio.syncStageMaskPreview();
    assert.equal(imageInstantiations, 2, 'retry after onerror creates a fresh Image');
    assert.equal(studio._stageMaskInFlight.size, 1);
    const abortImg = pendingImages.pop();
    abortImg.onabort?.();
    assert.equal(studio._stageMaskInFlight.size, 0, 'onabort removes entry from _stageMaskInFlight');
    assert.equal(studio._stageMaskPendingRequest, null, 'onabort clears pending request');

    imageMode = 'throw';
    studio.syncStageMaskPreview();
    assert.equal(imageInstantiations, 3, 'retry after onabort attempts load');
    assert.equal(studio._stageMaskInFlight.size, 0, 'synchronous img.src throw cleans up _stageMaskInFlight');
    assert.equal(studio._stageMaskPendingRequest, null, 'synchronous img.src throw clears pending request');

    // 2. Slow-load onload draws the latest tick's interpolated transform (not the initial frame 0)
    imageMode = 'defer';
    playheadFrame = 0;
    studio.syncStageMaskPreview();
    assert.equal(imageInstantiations, 4);
    assert.equal(pendingImages.length, 1);
    // Advance to frame 12 (midpoint: tx=24, ty=-12, sx=1.25, sy=1.25, rot_deg=12) while image is still loading
    playheadFrame = 12;
    studio.syncStageMaskPreview();
    assert.equal(imageInstantiations, 4, 'deduplicates in-flight load while updating pending request');
    studio.stageMaskPreview._ops.length = 0;
    const loadedImg = pendingImages.pop();
    loadedImg.onload?.();
    assert.equal(studio.stageMaskPreview.hidden, false);
    const translates = studio.stageMaskPreview._ops.filter(([op]) => op === 'translate');
    const rotates = studio.stageMaskPreview._ops.filter(([op]) => op === 'rotate');
    assert.ok(
      translates.some(([, x, y]) => Math.abs(x - (320 + 24)) < 1e-6 && Math.abs(y - (180 - 12)) < 1e-6),
      'onload draws using latest tick tx=24, ty=-12',
    );
    assert.ok(
      rotates.some(([, rad]) => Math.abs(rad - (12 * Math.PI) / 180) < 1e-6),
      'onload draws using latest tick rot_deg=12',
    );

    // 3. Without ResizeObserver, rect changes re-measure on next sync without needing a window resize event
    assert.equal(studio.stageMaskPreview.style.width, '800px');
    assert.equal(studio.stageMaskPreview.style.height, '460px');
    seqStageRect = { left: 10, top: 20, width: 640, height: 360 };
    studio.syncStageMaskPreview();
    assert.equal(studio.stageMaskPreview.style.width, '640px', 're-measures width when ResizeObserver is unavailable');
    assert.equal(studio.stageMaskPreview.style.height, '360px', 're-measures height when ResizeObserver is unavailable');

    // applyLayout() and applyTimelineMinimized() dirty layout state
    studio._stageMaskLayoutDirty = false;
    studio.applyLayout();
    assert.equal(studio._stageMaskLayoutDirty, true, 'applyLayout marks stage mask layout dirty');
    studio._stageMaskLayoutDirty = false;
    studio.layout.minimized = true;
    studio.applyTimelineMinimized();
    assert.equal(studio._stageMaskLayoutDirty, true, 'applyTimelineMinimized marks layout dirty on effective transition');
    studio._stageMaskLayoutDirty = false;
    studio.applyTimelineMinimized();
    assert.equal(studio._stageMaskLayoutDirty, false, 'applyTimelineMinimized leaves dirty flag unchanged when effective state is unchanged');

    // 4. destroy() clears all stage mask caches/state even when root.hidden === true and blocks stale onload repopulation
    // Populate both cache and an in-flight load for a second mask file
    patch.spatial_mask.file = { filename: 'second_mask.png', subfolder: 'h3_previews', type: 'output' };
    studio.syncStageMaskPreview();
    assert.equal(studio._stageMaskImageCache.size, 1);
    assert.equal(studio._stageMaskInFlight.size, 1);
    assert.ok(studio._stageMaskPendingRequest);
    assert.ok(studio._stageMaskClipSpanCache);
    assert.ok(studio._stageMaskLayoutRefEl);
    const inFlightBeforeDestroy = pendingImages.pop();

    studio.root.hidden = true;
    studio.destroy();
    assert.equal(studio._stageMaskImageCache.size, 0, 'destroy() clears _stageMaskImageCache when root.hidden is true');
    assert.equal(studio._stageMaskInFlight.size, 0, 'destroy() clears _stageMaskInFlight when root.hidden is true');
    assert.equal(studio._stageMaskPendingRequest, null, 'destroy() clears _stageMaskPendingRequest when root.hidden is true');
    assert.equal(studio._stageMaskClipSpanCache, null, 'destroy() clears _stageMaskClipSpanCache when root.hidden is true');
    assert.equal(studio._stageMaskLayoutRefEl, null, 'destroy() clears _stageMaskLayoutRefEl when root.hidden is true');
    assert.equal(studio._onStageMaskPreviewResize, null, 'destroy() nulls _onStageMaskPreviewResize');

    inFlightBeforeDestroy.onload?.();
    assert.equal(studio._stageMaskImageCache.size, 0, 'in-flight onload after destroy() does not repopulate cache');
  } finally {
    globalThis.Image = origImage;
    globalThis.matchMedia = origMatchMedia;
    globalThis.MutationObserver = origMutationObserver;
    globalThis.ResizeObserver = origResizeObserver;
    globalThis.innerWidth = origInnerWidth;
    globalThis.innerHeight = origInnerHeight;
    globalThis.addEventListener = origAddEventListener;
    globalThis.removeEventListener = origRemoveEventListener;
  }
});

test('PatchInspector preserves UI state and avoids false confirmation when clearing mask/boxes fails on overlapping masked patches', async () => {
  setupDomWithCanvas();
  const { PatchInspector } = await import('../../web/h3c_patch_inspector.mjs');

  const maskA = {
    file: { filename: 'mask_a.png', subfolder: 'h3_previews', type: 'output' },
    feather_px: 12,
    invert: false,
    keyframes: [
      { frame: 10, tx: 0, ty: 0, sx: 1, sy: 1, rot_deg: 0 },
      { frame: 30, tx: 10, ty: 0, sx: 1, sy: 1, rot_deg: 0 },
    ],
  };
  const maskB = { file: { filename: 'mask_b.png', subfolder: 'h3_previews', type: 'output' }, feather_px: 12, invert: false };
  const changeBox = {
    id: 1,
    intent: 'change',
    note: 'sign',
    keyframes: [{ frame: 10, bbox: [0.1, 0.1, 0.3, 0.3], visible: true }],
  };

  const clip = {
    id: 'b1',
    frames: 80,
    prompt: 'base clip',
    patches: [
      {
        id: 'p1',
        kind: 'ai_chunk',
        in_frame: 10,
        out_frame: 50,
        prompt: 'patch 1',
        seed: 101,
        audio_mode: 'keep_original',
        bypass: false,
        lock_to_boxes: true,
        visual_boxes: [structuredClone(changeBox)],
        spatial_mask: structuredClone(maskA),
      },
      {
        id: 'p2',
        kind: 'ai_chunk',
        in_frame: 20,
        out_frame: 40,
        prompt: 'patch 2',
        seed: 202,
        audio_mode: 'keep_original',
        bypass: false,
        spatial_mask: structuredClone(maskB),
      },
    ],
  };

  const setBoxesCalls = [];
  const editor = {
    state: { version: 1, boxes: [clip], settings: { width: 640, height: 360 } },
    host: {
      stillReceipts: () => [],
      viewUrl: (f) => `/view?filename=${f.filename}`,
      connected: () => true,
      context: () => 39,
      runningBox: () => null,
      undoStep: () => {},
    },
    readOnly: [],
    commit: () => {},
    sync: () => {},
    isPatchStale: () => false,
    render: () => {},
  };
  const studio = {
    stage: document.createElement('div'),
    editor,
    refresh: () => {},
    syncStageMaskPreview: () => {},
    _stageAnnotations: {
      setBoxes: (boxes) => setBoxesCalls.push(structuredClone(boxes)),
    },
  };

  const inspector = new PatchInspector({ editor, studio });
  inspector.show('b1', 'p1');
  const reqKey = 'b1:p1';

  // Seed transient UI state that must NOT be wiped when _update rejects due to video-channel overlap.
  inspector._boxesOverlayOpen = true;
  inspector._boxMaskDirtyKeys.add(reqKey);
  inspector._selectedMaskKeyframeFrames.set(reqKey, 10);
  inspector._maskSaveTargetFrame = 10;
  inspector._maskDirty = true;

  // 1. clearSpatialMask rejects due to overlap with active p2 -> no canvas reset, no green note, state intact.
  inspector.clearSpatialMask();
  assert.ok(clip.patches[0].spatial_mask != null, 'clearSpatialMask leaves spatial_mask intact on conflict');
  assert.equal(clip.patches[0].lock_to_boxes, true, 'clearSpatialMask leaves lock_to_boxes intact on conflict');
  assert.equal(inspector._maskNotes.get(reqKey), undefined, 'clearSpatialMask does not set false green confirmation');
  assert.equal(inspector.note?.problem, true, 'clearSpatialMask surfaces overlap conflict error');
  assert.equal(inspector._maskDirty, true, 'clearSpatialMask does not reset mask canvas state on conflict');
  assert.equal(inspector._selectedMaskKeyframeFrames.get(reqKey), 10, 'selected mask keyframe frame preserved');
  assert.equal(inspector._maskSaveTargetFrame, 10, 'mask save target frame preserved');
  assert.equal(inspector._boxMaskDirtyKeys.has(reqKey), true, 'dirty box-mask key preserved');

  // 2. setLockToBoxes(false) rejects -> no false "Region lock disabled" note, state intact.
  inspector.note = null;
  await inspector.setLockToBoxes(false);
  assert.equal(clip.patches[0].lock_to_boxes, true, 'setLockToBoxes(false) leaves lock_to_boxes intact on conflict');
  assert.ok(clip.patches[0].spatial_mask != null, 'setLockToBoxes(false) leaves spatial_mask intact on conflict');
  assert.equal(inspector._maskNotes.get(reqKey), undefined, 'setLockToBoxes(false) does not set false green note');
  assert.equal(inspector.note?.problem, true, 'setLockToBoxes(false) surfaces overlap conflict error');
  assert.equal(inspector._boxMaskDirtyKeys.has(reqKey), true, 'dirty box-mask key preserved after setLockToBoxes conflict');

  // 3. clearVisualBoxes rejects -> Stage overlay boxes NOT cleared, visual_boxes intact.
  inspector.note = null;
  inspector.clearVisualBoxes();
  assert.equal(clip.patches[0].visual_boxes.length, 1, 'clearVisualBoxes leaves visual_boxes intact on conflict');
  assert.equal(clip.patches[0].lock_to_boxes, true);
  assert.equal(setBoxesCalls.length, 0, 'clearVisualBoxes does not clear Stage overlay boxes on conflict');
  assert.equal(inspector.note?.problem, true, 'clearVisualBoxes surfaces overlap conflict error');
  assert.equal(inspector._boxMaskDirtyKeys.has(reqKey), true);

  // 4. Removing the last Change box chip rejects -> Stage overlay boxes NOT cleared, visual_boxes intact.
  inspector.note = null;
  const chip = inspector.visualBoxesChipsEl?.childNodes?.[0];
  const removeBtn = chip?.childNodes?.[1];
  assert.ok(removeBtn, 'box chip remove button rendered');
  removeBtn.click();
  assert.equal(clip.patches[0].visual_boxes.length, 1, 'removing last Change box leaves visual_boxes intact on conflict');
  assert.equal(clip.patches[0].lock_to_boxes, true);
  assert.equal(setBoxesCalls.length, 0, 'removing last Change box does not clear Stage overlay boxes on conflict');
  assert.equal(inspector.note?.problem, true, 'removing last Change box surfaces overlap conflict error');
  assert.equal(inspector._boxMaskDirtyKeys.has(reqKey), true);

  // 5. Stage Visual Boxes overlay edits (_handleVisualBoxesChanged: Clear all / switch last Change to Keep)
  // reject on conflict, preserve _boxMaskDirtyKeys, and roll back StageAnnotationsOverlay via setBoxes.
  inspector.note = null;
  inspector._handleVisualBoxesChanged('b1', 'p1', []);
  assert.equal(clip.patches[0].visual_boxes.length, 1, '_handleVisualBoxesChanged([]) leaves visual_boxes intact on conflict');
  assert.equal(clip.patches[0].lock_to_boxes, true, '_handleVisualBoxesChanged([]) leaves lock_to_boxes intact on conflict');
  assert.ok(clip.patches[0].spatial_mask != null, '_handleVisualBoxesChanged([]) leaves spatial_mask intact on conflict');
  assert.equal(inspector._boxMaskDirtyKeys.has(reqKey), true, '_handleVisualBoxesChanged([]) preserves _boxMaskDirtyKeys on conflict');
  assert.equal(inspector.note?.problem, true, '_handleVisualBoxesChanged([]) surfaces overlap conflict error');
  assert.equal(setBoxesCalls.length, 1, '_handleVisualBoxesChanged([]) resyncs Stage overlay via setBoxes on conflict');
  assert.deepEqual(setBoxesCalls[0], clip.patches[0].visual_boxes, 'Stage overlay resynced to live visual_boxes');

  inspector.note = null;
  inspector._handleVisualBoxesChanged('b1', 'p1', [{ ...structuredClone(changeBox), intent: 'keep' }]);
  assert.equal(clip.patches[0].visual_boxes[0].intent, 'change', 'switching last Change box to Keep rolls back on conflict');
  assert.equal(clip.patches[0].lock_to_boxes, true);
  assert.ok(clip.patches[0].spatial_mask != null);
  assert.equal(inspector._boxMaskDirtyKeys.has(reqKey), true, 'switching last Change box to Keep preserves _boxMaskDirtyKeys on conflict');
  assert.equal(inspector.note?.problem, true);
  assert.equal(setBoxesCalls.length, 2, 'switching last Change box to Keep resyncs Stage overlay via setBoxes on conflict');
  assert.deepEqual(setBoxesCalls[1], clip.patches[0].visual_boxes);

  // 6. Once overlapping p2 is bypassed, setLockToBoxes(false) and clearVisualBoxes succeed normally.
  clip.patches[1].bypass = true;
  inspector.note = null;
  await inspector.setLockToBoxes(false);
  assert.equal(clip.patches[0].lock_to_boxes, false);
  assert.equal(clip.patches[0].spatial_mask, null);
  assert.equal(inspector._maskNotes.get(reqKey)?.text, 'Region lock disabled (visual boxes kept).');
  assert.equal(inspector._boxMaskDirtyKeys.has(reqKey), false);

  inspector.clearVisualBoxes();
  assert.equal(clip.patches[0].visual_boxes, null);
  assert.equal(setBoxesCalls.length, 3);
  assert.deepEqual(setBoxesCalls[2], []);
});




