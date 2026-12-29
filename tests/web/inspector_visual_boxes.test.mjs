import test from 'node:test';
import assert from 'node:assert/strict';
import { buttonNamed, findAll, installDom } from './fake_dom.mjs';

function setupStudioDom() {
  installDom();
  const body = document.createElement('body');
  const docEl = document.createElement('html');
  document.body = body;
  document.documentElement = docEl;

  const docListeners = new Map();
  document.addEventListener = (type, fn) => {
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  };
  document.removeEventListener = (type, fn) => {
    docListeners.set(type, (docListeners.get(type) ?? []).filter((item) => item !== fn));
  };
  document.dispatchEvent = (event) => {
    for (const fn of [...(docListeners.get(event.type) ?? [])]) fn(event);
    return true;
  };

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
  proto.getBoundingClientRect = function getBoundingClientRect() {
    if (this._rect) return this._rect;
    return { left: 0, top: 0, right: 640, bottom: 360, width: 640, height: 360 };
  };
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
      if (s === 'video:not(.h3cx-live)') return tag === 'video' && !this.classList?.contains('h3cx-live');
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
      if (s === 'video:not(.h3cx-live)') return node.tagName === 'VIDEO' && !node.classList?.contains('h3cx-live');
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
  proto.pause ??= function pause() { this.paused = true; };
  proto.play ??= function play() { this.paused = false; return Promise.resolve(); };
  proto.load ??= () => {};
  proto.showModal ??= function showModal() { this.open = true; };
  proto.close ??= function close() { this.open = false; };
  proto.scrollIntoView ??= () => {};
  proto.setPointerCapture ??= () => {};
  proto.releasePointerCapture ??= () => {};
  proto.click = function click() {
    if (this.disabled) return;
    if (this.tagName === 'INPUT' && this.type === 'checkbox') {
      this.checked = !this.checked;
      this.dispatchEvent({ type: 'change', target: this, bubbles: true, preventDefault() {}, stopPropagation() {} });
      return;
    }
    this.dispatchEvent({ type: 'click', target: this, bubbles: true, button: 0, preventDefault() {}, stopPropagation() {} });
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
    const lower = String(tag).toLowerCase();
    if (lower === 'video') {
      node.paused = true;
      node.currentTime = 0;
      node.duration = 10;
      node.readyState = 2;
      node.playbackRate = 1;
      node.videoWidth = 640;
      node.videoHeight = 360;
    } else if (lower === 'canvas') {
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

  globalThis.window = globalThis;
  globalThis.addEventListener ??= () => {};
  globalThis.removeEventListener ??= () => {};
  globalThis.innerWidth = 1440;
  globalThis.innerHeight = 900;
  globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  globalThis.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
  globalThis.localStorage = { getItem: () => null, setItem() {} };
  globalThis.CustomEvent ??= class CustomEvent {
    constructor(type, init = {}) {
      this.type = type;
      this.bubbles = Boolean(init.bubbles);
      this.detail = init.detail;
    }
    preventDefault() {}
    stopPropagation() {}
  };
  globalThis.getComputedStyle = () => ({ getPropertyValue: () => '', paddingLeft: '0px', paddingRight: '0px' });
  globalThis.requestAnimationFrame = () => 1;
  globalThis.cancelAnimationFrame = () => {};
  globalThis.Image = class FakeImage {
    set src(v) {
      this._src = v;
      if (typeof this.onload === 'function') this.onload();
    }
    get src() { return this._src; }
  };
}

const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

async function makeStudioHarness(doc, {
  status = null,
  runStoryExpandImpl = null,
  chunkEditImpl = null,
  compileMaskImpl = null,
  uploadMaskImpl = null,
  storySettings = { preferred_backend: 'http', chunk_media_mode: 'auto' },
} = {}) {
  setupStudioDom();
  const [{ Studio }, { TimelineEditor }, model] = await Promise.all([
    import('../../web/h3c_studio.mjs'),
    import('../../web/h3c_timeline_editor.mjs'),
    import('../../web/h3c_timeline_model.mjs'),
  ]);

  const calls = {
    expand: [],
    chunkEdit: [],
    compileMask: [],
    uploadMask: [],
    queued: [],
  };

  let rawJson = JSON.stringify(doc);
  const host = {
    sequenceName: () => 'seq_boxes',
    read: () => rawJson,
    write: (text) => { rawJson = text; },
    context: () => 39,
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    hasVideo: () => true,
    hasTextGenerator: () => false,
    hasTextAi: () => true,
    aiSettingsChecked: () => true,
    triggerWordsInfo: () => ({}),
    story: () => null,
    storyBusy: () => false,
    timelineSize: () => [doc.settings?.width ?? 1280, doc.settings?.height ?? 720],
    viewUrl: (file) => file?.filename ? `/view?filename=${file.filename}${file.v ? `&v=${file.v}` : ''}` : '',
    watch: () => ({ running: false, preview: null }),
    runningBox: () => null,
    runningBridge: () => null,
    title: () => 'Test Sequence',
    titleOf: (id) => id,
    savedBar: document.createElement('span'),
    preflight: async () => ({ cancelled: false, receipt: null }),
    status: () => {},
    refresh: () => {},
    changed: () => {},
    loaded: () => {},
    undoStep: () => {},
    undo: () => {},
    redo: () => {},
    history: {
      canUndo: () => false,
      canRedo: () => false,
      entries: () => [],
      endGroup: () => {},
      subscribe: () => () => {},
    },
    takes: async () => ({ ok: true, box: { takes: [] }, patch: { takes: [] } }),
    storyClient: {
      loadSettings: async () => ({ ok: true, settings: storySettings, active_backend: 'http', chunk_media_route: { mode: 'keyframes', reason: 'HTTP vision backend' } }),
      chunkEdit: async (payload) => {
        calls.chunkEdit.push(payload);
        if (chunkEditImpl) return chunkEditImpl(payload);
        return { ok: true, prompt: 'Clean street scene', note: 'Drafted from boxes', exit_mode: 'keep_ending', audio_mode: 'keep_original', loosen_ref: false };
      },
    },
    runStoryExpand: async (boxId, opts) => {
      calls.expand.push({ boxId, ...opts });
      if (runStoryExpandImpl) return runStoryExpandImpl(boxId, opts);
      return { ok: true, media_route: { mode: 'keyframes', reason: '2 annotated keyframes' } };
    },
    chunkEdit: async (payload) => {
      calls.chunkEdit.push(payload);
      if (chunkEditImpl) return chunkEditImpl(payload);
      return { ok: true, prompt: 'Clean street scene', note: 'Drafted from boxes', exit_mode: 'keep_ending', audio_mode: 'keep_original', loosen_ref: false };
    },
    compilePatchMaskFromBoxes: async (payload) => {
      calls.compileMask.push(payload);
      if (compileMaskImpl) return compileMaskImpl(payload);
      return {
        file: { filename: 'box_mask_1.png', subfolder: 'h3_previews', type: 'output' },
        feather_px: payload.feather_px ?? 16,
        invert: Boolean(payload.invert),
        bbox: [0.1, 0.2, 0.3, 0.4],
      };
    },
    uploadPatchMask: async (fileObj) => {
      calls.uploadMask.push(fileObj);
      if (uploadMaskImpl) return uploadMaskImpl(fileObj);
      return { filename: 'brush_mask_1.png', subfolder: 'h3_previews', type: 'output' };
    },
    queue: async (...args) => {
      calls.queued.push(args);
      return { ok: true };
    },
    queueSteps: async (steps) => {
      calls.queued.push(steps);
      return { ok: true };
    },
    stillReceipts: () => [],
  };

  const editor = new TimelineEditor(host);
  host.editor = editor;
  editor.load();
  if (status) editor.setStatus(status);

  const studio = new Studio();
  studio.host = host;
  studio.root.hidden = false;
  document.body.append(studio.root);
  studio.borrow();
  studio.refresh();
  await tick();

  return { studio, editor, host, calls, model };
}

test('test_revise_clip_boxes_transient_state_and_payload', async () => {
  const doc = {
    version: 1,
    prompt: '',
    story: { title: 'Street Scene', premise: 'A quiet night street' },
    settings: { width: 1280, height: 720 },
    boxes: [
      { id: 'c1', frames: 73, prompt: 'A quiet street at night.' },
      { id: 'c2', frames: 73, prompt: 'Unrendered clip.' },
    ],
  };
  const statusV1 = {
    ok: true,
    boxes: [
      {
        id: 'c1',
        status: 'done',
        created: '2026-12-29T01:00:00',
        video: { file: { filename: 'c1_v1.mp4', subfolder: 'h3_previews', type: 'output', v: '1' } },
      },
      { id: 'c2', status: 'pending', video: null },
    ],
  };

  const { studio, editor, calls } = await makeStudioHarness(doc, { status: statusV1 });

  // Clip 1 is rendered -> Draw boxes on Stage is enabled, but Vision input stays disabled until a box is drawn
  editor.select(0);
  studio.refresh();
  assert.ok(editor.reviseDrawBoxesBtn, 'TimelineEditor must expose reviseDrawBoxesBtn');
  assert.equal(editor.reviseDrawBoxesBtn.disabled, false);
  assert.ok(editor.reviseMediaModeSelect, 'Revise clip with AI must expose Vision input select');
  assert.equal(editor.reviseMediaModeSelect.disabled, true, 'Vision input must be disabled when zero boxes are drawn');
  assert.match(editor.reviseMediaModeSelect.title, /box/i);
  assert.ok(editor._reviseBoxesByClip instanceof Map, 'TimelineEditor must store transient _reviseBoxesByClip Map');

  // Open Draw boxes on Stage -> mounts StageAnnotationsOverlay in Studio.stage
  editor.reviseDrawBoxesBtn.click();
  assert.equal(studio._stageAnnotations.isOpen(), true);

  // Draw a box on Stage via overlay pointer drag and add a note
  const surface = studio.stage.querySelector('.h3csa-surface');
  assert.ok(surface, 'StageAnnotationsOverlay surface should be mounted in Studio.stage');
  surface._rect = { left: 0, top: 0, right: 640, bottom: 360, width: 640, height: 360 };
  surface.dispatchEvent({ type: 'pointerdown', clientX: 64, clientY: 36, pointerId: 1, button: 0, preventDefault() {}, stopPropagation() {} });
  surface.dispatchEvent({ type: 'pointermove', clientX: 256, clientY: 216, pointerId: 1, preventDefault() {}, stopPropagation() {} });
  surface.dispatchEvent({ type: 'pointerup', clientX: 256, clientY: 216, pointerId: 1, preventDefault() {}, stopPropagation() {} });

  const noteInput = studio.stage.querySelector('.h3csa-note');
  assert.ok(noteInput, 'Overlay toolbar note input should exist');
  noteInput.value = 'remove duplicate hooded figure';
  noteInput.dispatchEvent({ type: 'input', target: noteInput });

  // Boxes stored transiently in _reviseBoxesByClip and badge updated to Boxes (1)
  const stored = editor.getReviseBoxes('c1');
  assert.equal(stored.length, 1);
  assert.equal(stored[0].note, 'remove duplicate hooded figure');
  assert.equal(editor.reviseBoxesBadgeEl.hidden, false);
  assert.equal(editor.reviseBoxesBadgeEl.textContent, 'Boxes (1)');

  // Select Vision input mode = keyframes (now enabled because a box is drawn)
  assert.ok(editor.reviseMediaModeSelect, 'Revise clip with AI must expose Vision input select');
  assert.equal(editor.reviseMediaModeSelect.disabled, false, 'Vision input must be enabled once at least one box is drawn');
  assert.doesNotMatch(editor.reviseMediaModeSelect.title, /at least one/i);
  editor.reviseMediaModeSelect.value = 'keyframes';
  editor.reviseMediaModeSelect.dispatchEvent({ type: 'change', target: editor.reviseMediaModeSelect });

  // Submit Apply change with EMPTY reviseInput (permitted because box #1 has a note)
  editor.reviseInput.value = '';
  editor.reviseApplyBtn.click();
  await tick();

  assert.equal(calls.expand.length, 1);
  assert.equal(calls.expand[0].boxId, 'c1');
  assert.equal(calls.expand[0].instruction, '');
  assert.equal(calls.expand[0].chunkMediaMode, 'keyframes');
  assert.equal(Array.isArray(calls.expand[0].visualBoxes), true);
  assert.equal(calls.expand[0].visualBoxes.length, 1);
  assert.equal(calls.expand[0].visualBoxes[0].note, 'remove duplicate hooded figure');
  assert.match(editor.reviseMediaRouteEl.textContent, /Keyframes/i);

  // Changing clip c1's render stamp clears _reviseBoxesByClip for c1
  editor.setStatus({
    ok: true,
    boxes: [
      {
        id: 'c1',
        status: 'done',
        created: '2026-12-29T02:00:00',
        video: { file: { filename: 'c1_v2.mp4', subfolder: 'h3_previews', type: 'output', v: '2' } },
      },
      { id: 'c2', status: 'pending', video: null },
    ],
  });
  studio.refresh();
  assert.equal(editor.getReviseBoxes('c1').length, 0);
  assert.equal(editor.reviseBoxesBadgeEl.hidden, true);
  assert.equal(editor.reviseMediaModeSelect.disabled, true, 'Vision input must re-disable after boxes are cleared');

  // On unrendered clip c2, Draw boxes on Stage and Vision input are both disabled
  editor.select(1);
  studio.refresh();
  assert.equal(editor.reviseDrawBoxesBtn.disabled, true);
  assert.equal(editor.reviseMediaModeSelect.disabled, true);
});

test('test_patch_inspector_lock_to_boxes_compiles_and_unlocks_cleanly', async () => {
  const changeBox = {
    id: 1,
    intent: 'change',
    note: 'remove foreground duplicate',
    keyframes: [{ frame: 10, bbox: [0.1, 0.2, 0.3, 0.4], visible: true }],
  };
  const keepBox = {
    id: 2,
    intent: 'keep',
    note: 'keep distant figure',
    keyframes: [{ frame: 10, bbox: [0.6, 0.3, 0.1, 0.2], visible: true }],
  };
  const doc = {
    version: 1,
    prompt: '',
    settings: { width: 1280, height: 720 },
    boxes: [{
      id: 'c1',
      frames: 73,
      prompt: 'Street scene',
      patches: [
        {
          id: 'p_both',
          kind: 'ai_chunk',
          in_frame: 0,
          out_frame: 50,
          prompt: 'Remove foreground duplicate',
          ref_mode: 'video_ref',
          visual_boxes: [changeBox, keepBox],
        },
        {
          id: 'p_keep_only',
          kind: 'ai_chunk',
          in_frame: 50,
          out_frame: 73,
          prompt: 'Keep only',
          ref_mode: 'video_ref',
          visual_boxes: [{ ...keepBox, id: 1, keyframes: [{ frame: 55, bbox: [0.6, 0.3, 0.1, 0.2], visible: true }] }],
        },
      ],
    }],
  };

  const { studio, editor, calls } = await makeStudioHarness(doc);
  studio.inspect({ kind: 'patch', boxId: 'c1', patchId: 'p_both', reveal: true });
  const pi = studio.patchInspector;

  assert.ok(pi.lockToBoxesInput, 'PatchInspector must expose lockToBoxesInput');
  assert.equal(pi.lockToBoxesInput.disabled, false);
  assert.equal(pi.lockToBoxesInput.checked, false);
  assert.equal(pi.lockChunkTipEl.hidden, true);

  // Set feather to 20 and tick Lock pixels outside Change boxes
  pi.boxFeatherInput.value = '20';
  pi.boxFeatherInput.dispatchEvent({ type: 'change', target: pi.boxFeatherInput });
  pi.lockToBoxesInput.click();
  await tick();

  assert.equal(calls.compileMask.length, 1);
  assert.deepEqual(calls.compileMask[0], {
    visual_boxes: [changeBox, keepBox],
    width: 1280,
    height: 720,
    in_frame: 0,
    out_frame: 50,
    feather_px: 20,
    invert: false,
  });

  const patch = editor.state.boxes[0].patches[0];
  assert.equal(patch.lock_to_boxes, true);
  assert.equal(patch.spatial_mask?.file?.filename, 'box_mask_1.png');
  assert.equal(pi.lockChunkTipEl.hidden, false, 'Inline @chunk removal tip must be visible when locked + video_ref');
  assert.match(pi.lockChunkTipEl.textContent, /@chunk/i);

  // Unchecking clears spatial_mask and lock_to_boxes while preserving visual_boxes
  pi.lockToBoxesInput.click();
  await tick();
  const unlockedPatch = editor.state.boxes[0].patches[0];
  assert.equal(unlockedPatch.spatial_mask, null);
  assert.equal(Boolean(unlockedPatch.lock_to_boxes), false);
  assert.equal(unlockedPatch.visual_boxes.length, 2);
  assert.equal(pi.lockChunkTipEl.hidden, true);

  // On patch with only "keep" boxes, Lock pixels outside Change boxes is disabled
  studio.inspect({ kind: 'patch', boxId: 'c1', patchId: 'p_keep_only', reveal: true });
  assert.equal(pi.lockToBoxesInput.disabled, true);
});

test('test_custom_brush_mask_clears_lock_to_boxes_preserving_boxes', async () => {
  const changeBox = {
    id: 1,
    intent: 'change',
    note: 'fix sign',
    keyframes: [{ frame: 10, bbox: [0.2, 0.2, 0.3, 0.3], visible: true }],
  };
  const doc = {
    version: 1,
    prompt: '',
    settings: { width: 640, height: 360 },
    boxes: [{
      id: 'c1',
      frames: 73,
      prompt: 'Street scene',
      patches: [
        {
          id: 'p_locked',
          kind: 'ai_chunk',
          in_frame: 0,
          out_frame: 40,
          prompt: 'Fix sign',
          visual_boxes: [changeBox],
          lock_to_boxes: true,
          spatial_mask: {
            file: { filename: 'box_mask_1.png', subfolder: 'h3_previews', type: 'output' },
            feather_px: 16,
            invert: false,
          },
        },
        {
          id: 'p_custom',
          kind: 'ai_chunk',
          in_frame: 40,
          out_frame: 73,
          prompt: 'Custom painted mask',
          spatial_mask: {
            file: { filename: 'painted.png', subfolder: 'h3_previews', type: 'output' },
            feather_px: 12,
            invert: false,
          },
        },
      ],
    }],
  };

  const { studio, editor, calls } = await makeStudioHarness(doc);

  // 1. Box-locked patch keeps Advanced brush mask collapsed by default
  studio.inspect({ kind: 'patch', boxId: 'c1', patchId: 'p_locked', reveal: true });
  const pi = studio.patchInspector;
  assert.ok(pi.advancedMaskDetailsEl, 'PatchInspector must expose collapsible advancedMaskDetailsEl');
  assert.equal(pi.advancedMaskDetailsEl.open, false);

  // Saving custom brush mask clears lock_to_boxes while preserving visual_boxes
  pi.openMaskEditor();
  await pi.saveSpatialMask();
  assert.equal(calls.uploadMask.length, 1);
  const lockedPatch = editor.state.boxes[0].patches[0];
  assert.equal(Boolean(lockedPatch.lock_to_boxes), false);
  assert.equal(lockedPatch.spatial_mask?.file?.filename, 'brush_mask_1.png');
  assert.equal(lockedPatch.visual_boxes.length, 1);
  assert.equal(lockedPatch.visual_boxes[0].note, 'fix sign');

  // Re-lock and verify uploading a custom file also clears lock_to_boxes while preserving visual_boxes
  editor.state.boxes[0].patches[0].lock_to_boxes = true;
  const fakePng = new Blob([new Uint8Array([137, 80, 78, 71])], { type: 'image/png' });
  await pi.uploadSpatialMaskFile(fakePng);
  const uploadedPatch = editor.state.boxes[0].patches[0];
  assert.equal(Boolean(uploadedPatch.lock_to_boxes), false);
  assert.equal(uploadedPatch.visual_boxes.length, 1);

  // 2. Patch with an existing custom non-box spatial_mask auto-expands Advanced brush mask
  studio.inspect({ kind: 'patch', boxId: 'c1', patchId: 'p_custom', reveal: true });
  assert.equal(pi.advancedMaskDetailsEl.open, true);
});

test('test_patch_inspector_ai_assist_forwards_visual_boxes_and_switches_base_take', async () => {
  const changeBox = {
    id: 1,
    intent: 'change',
    note: 'remove foreground hooded man',
    keyframes: [{ frame: 10, bbox: [0.1, 0.2, 0.3, 0.4], visible: true }],
  };
  const doc = {
    version: 1,
    prompt: '',
    settings: { width: 1280, height: 720 },
    boxes: [{
      id: 'c1',
      frames: 73,
      prompt: 'Street scene',
      patches: [{
        id: 'p1',
        kind: 'ai_chunk',
        in_frame: 0,
        out_frame: 50,
        prompt: '',
        visual_boxes: [changeBox],
      }],
    }],
  };
  const statusWithStack = {
    ok: true,
    boxes: [{
      id: 'c1',
      status: 'done',
      video: { file: { filename: 'c1_base.mp4', subfolder: 'h3_previews', type: 'output' } },
      stack: { file: { filename: 'c1_stacked.mp4', subfolder: 'h3_previews', type: 'output' } },
    }],
  };

  const { studio, calls } = await makeStudioHarness(doc, { status: statusWithStack });
  studio.inspect({ kind: 'patch', boxId: 'c1', patchId: 'p1', reveal: true });
  const pi = studio.patchInspector;

  const activeVideoSrc = () => studio.activeVideo()?.src || studio.activeVideo()?.getAttribute?.('src') || '';

  // Initially Stage plays the stacked composite video
  assert.match(activeVideoSrc(), /c1_stacked\.mp4/);
  assert.equal(studio.activeVideo()?.dataset?.stacked, '1');

  // 1. Clicking Ask AI with empty text input succeeds when a box has a note and forwards visual_boxes
  pi.aiInput.value = '';
  await pi.askAi();
  assert.equal(calls.chunkEdit.length, 1);
  assert.deepEqual(calls.chunkEdit[0].visual_boxes, [changeBox]);

  // 2. Open Advanced brush mask first -> switches Stage to raw base take
  pi.openMaskEditor();
  assert.equal(pi._maskOpen, true);
  assert.match(activeVideoSrc(), /c1_base\.mp4/);
  assert.equal(studio.activeVideo()?.dataset?.stacked, '');

  // 3. Opening Draw boxes on Stage closes the open Advanced brush mask overlay (single-active-overlay) and keeps raw base take
  pi.visualBoxesToggleBtn.click();
  assert.equal(pi._maskOpen, false, 'Opening box overlay must close open Advanced brush mask');
  assert.equal(studio._stageAnnotations.isOpen(), true);
  assert.match(activeVideoSrc(), /c1_base\.mp4/);
  assert.equal(studio.activeVideo()?.dataset?.stacked, '');

  // 4. Closing the box overlay restores the previous stacked Stage video
  studio.closeStageOverlays();
  assert.equal(studio._stageAnnotations.isOpen(), false);
  assert.match(activeVideoSrc(), /c1_stacked\.mp4/);
  assert.equal(studio.activeVideo()?.dataset?.stacked, '1');
});

test('test_patch_inspector_prerender_dirty_sync_and_letterboxed_brush_coords', async () => {
  const changeBox = {
    id: 1,
    intent: 'change',
    note: 'fix area',
    keyframes: [{ frame: 10, bbox: [0.1, 0.2, 0.3, 0.4], visible: true }],
  };
  const doc = {
    version: 1,
    prompt: '',
    settings: { width: 1280, height: 720 },
    boxes: [{
      id: 'c1',
      frames: 73,
      prompt: 'Street scene',
      patches: [{
        id: 'p1',
        kind: 'ai_chunk',
        in_frame: 0,
        out_frame: 50,
        prompt: 'Fix area',
        visual_boxes: [changeBox],
        lock_to_boxes: true,
        spatial_mask: {
          file: { filename: 'old_box_mask.png', subfolder: 'h3_previews', type: 'output' },
          feather_px: 16,
          invert: false,
        },
      }],
    }],
  };

  const { studio, calls } = await makeStudioHarness(doc);
  studio.inspect({ kind: 'patch', boxId: 'c1', patchId: 'p1', reveal: true });
  const pi = studio.patchInspector;

  // Edit box while overlay is open (marks dirty) and trigger Render patch before closing overlay
  pi.visualBoxesToggleBtn.click();
  pi._handleVisualBoxesChanged('c1', 'p1', [
    { ...changeBox, keyframes: [{ frame: 10, bbox: [0.2, 0.2, 0.4, 0.4], visible: true }] },
  ]);
  await pi.renderChunk();

  assert.equal(calls.compileMask.length, 1, 'renderChunk must compile dirty box mask before queueing');
  assert.equal(calls.queued.length, 1);

  // Verify letterbox-accurate pointOf on a 9:16 portrait brush canvas inside a 640x360 landscape box
  studio.closeStageOverlays();
  pi.openMaskEditor();
  const canvas = pi._maskCanvasEl;
  canvas.width = 360;
  canvas.height = 640;
  canvas._rect = { left: 0, top: 0, right: 640, bottom: 360, width: 640, height: 360 };
  // Portrait 360x640 contained in 640x360 has rendered width 202.5 centered at left = 218.75..421.25.
  // Clicking center (320, 180) must map to canvas (180, 320), not (180, 320) by accident — test left edge of pillarboxed video (218.75, 180) -> x ~ 0!
  canvas.dispatchEvent({ type: 'pointerdown', clientX: 218.75, clientY: 180, pointerId: 9, button: 0, preventDefault() {} });
  canvas.dispatchEvent({ type: 'pointerup', clientX: 218.75, clientY: 180, pointerId: 9, preventDefault() {} });
  const stroke = pi._maskStrokes[pi._maskStrokes.length - 1];
  assert.ok(stroke && stroke.points.length >= 1);
  assert.ok(stroke.points[0].x < 1, `expected pillarbox left edge to map near x=0, got ${stroke.points[0].x}`);
  assert.ok(Math.abs(stroke.points[0].y - 320) < 2, `expected vertical midpoint to map near y=320, got ${stroke.points[0].y}`);
});

test('test_closing_inspector_and_deleting_patch_unmounts_stage_overlays', async () => {
  const changeBox = {
    id: 1,
    intent: 'change',
    note: 'remove pole',
    keyframes: [{ frame: 10, bbox: [0.1, 0.2, 0.3, 0.4], visible: true }],
  };
  const doc = {
    version: 1,
    prompt: '',
    settings: { width: 1280, height: 720 },
    boxes: [{
      id: 'c1',
      frames: 73,
      prompt: 'Street scene',
      patches: [{
        id: 'p1',
        kind: 'ai_chunk',
        in_frame: 0,
        out_frame: 50,
        prompt: 'Remove pole',
        visual_boxes: [changeBox],
      }],
    }],
  };
  const statusWithStack = {
    ok: true,
    boxes: [{
      id: 'c1',
      status: 'done',
      video: { file: { filename: 'c1_base.mp4', subfolder: 'h3_previews', type: 'output' } },
      stack: { file: { filename: 'c1_stacked.mp4', subfolder: 'h3_previews', type: 'output' } },
    }],
  };

  const { studio, editor } = await makeStudioHarness(doc, { status: statusWithStack });
  const activeVideoSrc = () => studio.activeVideo()?.src || studio.activeVideo()?.getAttribute?.('src') || '';

  studio.inspect({ kind: 'patch', boxId: 'c1', patchId: 'p1', reveal: true });
  const pi = studio.patchInspector;
  assert.match(activeVideoSrc(), /c1_stacked\.mp4/);

  // 1. Closing Inspector while Stage box overlay is open unmounts overlay and restores stacked Stage playback
  pi.visualBoxesToggleBtn.click();
  assert.equal(studio._stageAnnotations.isOpen(), true);
  assert.match(activeVideoSrc(), /c1_base\.mp4/);

  studio.setInspectorVisible(false);
  assert.equal(studio._stageAnnotations.isOpen(), false, 'Closing inspector must unmount open Stage box overlay');
  assert.equal(studio._forceBaseTake, false, 'Closing inspector must release _forceBaseTake');
  assert.match(activeVideoSrc(), /c1_stacked\.mp4/);
  assert.equal(studio.activeVideo()?.dataset?.stacked, '1');

  // 2. Closing Inspector while Advanced brush mask overlay is open unmounts mask overlay and restores stacked playback
  studio.setInspectorVisible(true);
  pi.openMaskEditor();
  assert.equal(pi._maskOpen, true);
  assert.match(activeVideoSrc(), /c1_base\.mp4/);

  studio.setInspectorVisible(false);
  assert.equal(pi._maskOpen, false, 'Closing inspector must unmount open Advanced brush mask overlay');
  assert.equal(studio._forceBaseTake, false);
  assert.match(activeVideoSrc(), /c1_stacked\.mp4/);

  // 3. Deleting the inspected patch while Stage box overlay is open closes overlay and restores stacked playback on render()
  studio.setInspectorVisible(true);
  pi.visualBoxesToggleBtn.click();
  assert.equal(studio._stageAnnotations.isOpen(), true);
  assert.match(activeVideoSrc(), /c1_base\.mp4/);

  editor.state.boxes[0].patches = [];
  pi.render();
  assert.equal(studio._stageAnnotations.isOpen(), false, 'Deleting inspected patch must close open Stage box overlay');
  assert.equal(studio._forceBaseTake, false);
  assert.match(activeVideoSrc(), /c1_stacked\.mp4/);
});

test('test_trimmed_multi_clip_raw_base_take_local_frame_and_chip_jump', async () => {
  const preTrimBox = {
    id: 1,
    intent: 'change',
    note: 'fix pre-trim frame 12',
    keyframes: [{ frame: 12, bbox: [0.2, 0.2, 0.3, 0.3], visible: true }],
  };
  const doc = {
    version: 1,
    prompt: '',
    settings: { width: 1280, height: 720 },
    boxes: [
      { id: 'c1', frames: 48, prompt: 'First clip' },
      {
        id: 'c2',
        frames: 96,
        trim_in: 24,
        trim_out: 80,
        prompt: 'Trimmed second clip',
        patches: [{
          id: 'p_trim',
          kind: 'ai_chunk',
          in_frame: 0,
          out_frame: 90,
          prompt: 'Fix pre-trim frame',
          visual_boxes: [preTrimBox],
        }],
      },
    ],
  };
  const statusMulti = {
    ok: true,
    full_video: { file: { filename: 'full.mp4', subfolder: 'h3_previews', type: 'output' }, ready: true },
    boxes: [
      {
        id: 'c1',
        status: 'done',
        video: { file: { filename: 'c1_base.mp4', subfolder: 'h3_previews', type: 'output' } },
      },
      {
        id: 'c2',
        status: 'done',
        video: { file: { filename: 'c2_base.mp4', subfolder: 'h3_previews', type: 'output' } },
        stack: { file: { filename: 'c2_stacked.mp4', subfolder: 'h3_previews', type: 'output' } },
      },
    ],
  };

  const { studio, editor } = await makeStudioHarness(doc, { status: statusMulti });
  editor.select(1);
  studio.inspect({ kind: 'patch', boxId: 'c2', patchId: 'p_trim', reveal: true });
  const pi = studio.patchInspector;

  // Open Draw boxes on Stage -> raw base take of trimmed clip c2 (dataset.stacked === '')
  pi.visualBoxesToggleBtn.click();
  const video = studio.activeVideo();
  assert.ok(video, 'Stage should mount raw base-take video');
  assert.equal(video.dataset.box, 'c2');
  assert.equal(video.dataset.view, 'take');
  assert.equal(video.dataset.stacked, '');

  // Scrubbing raw base take to untrimmed frame 12 (< trim_in=24) must report exact local frame 12
  video.currentTime = 12 / 24;
  studio.syncPlayhead(video);
  assert.equal(studio.clipLocalFrameFor('c2'), 12, 'clipLocalFrameFor must return exact untrimmed base-take frame 12');

  // Move video elsewhere, then click chip #1 (at f12) -> must seek directly on raw base take and stay in 'take' view
  video.currentTime = 40 / 24;
  const chipBtn = pi.visualBoxesChipsEl.querySelector('.h3cp-box-chip-btn');
  assert.ok(chipBtn, 'Box chip button should be rendered');
  chipBtn.click();

  assert.equal(studio.view, 'take', 'Chip jump on raw base take must not eject Stage to full view');
  assert.equal(studio.activeVideo(), video);
  assert.ok(Math.abs(video.currentTime - 12 / 24) < 1e-6, `expected video.currentTime=0.5, got ${video.currentTime}`);
  assert.equal(studio.clipLocalFrameFor('c2'), 12);
  assert.equal(studio._stageAnnotations._currentFrame, 12);
});
