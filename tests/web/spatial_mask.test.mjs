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
