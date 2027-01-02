import test from 'node:test';
import assert from 'node:assert/strict';
import { buttonNamed, findAll, installDom } from '../web/fake_dom.mjs';

function setupMaskTestDom() {
  installDom();
  const body = document.createElement('body');
  const docEl = document.createElement('html');
  document.body = body;
  document.documentElement = docEl;

  const docListeners = new Map();
  document.addEventListener = (type, fn, capture = false) => {
    const key = `${type}:${Boolean(capture)}`;
    if (!docListeners.has(key)) docListeners.set(key, []);
    docListeners.get(key).push(fn);
  };
  document.removeEventListener = (type, fn, capture = false) => {
    const key = `${type}:${Boolean(capture)}`;
    docListeners.set(key, (docListeners.get(key) ?? []).filter((f) => f !== fn));
  };
  document.dispatchDocEvent = (event, capture = true) => {
    const key = `${event.type}:${Boolean(capture)}`;
    for (const fn of [...(docListeners.get(key) ?? [])]) fn(event);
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
  proto.insertBefore = function insertBefore(node, ref) {
    node.parentNode?.removeChild(node);
    const idx = ref ? this.childNodes.indexOf(ref) : -1;
    if (idx < 0) this.childNodes.push(node);
    else this.childNodes.splice(idx, 0, node);
    node.parentNode = this;
    return node;
  };
  proto.getBoundingClientRect = () => ({ left: 0, top: 0, right: 640, bottom: 360, width: 640, height: 360 });
  proto.getClientRects = () => [proto.getBoundingClientRect()];
  proto.setCustomValidity = () => {};
  proto.checkValidity = () => true;
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
  proto.focus = function focus() {
    const prev = document.activeElement;
    if (prev && prev !== this) {
      prev.dispatchEvent({ type: 'blur', target: prev, preventDefault() {}, stopPropagation() {} });
    }
    document.activeElement = this;
    this.dispatchEvent({ type: 'focus', target: this, preventDefault() {}, stopPropagation() {} });
    document.dispatchDocEvent({ type: 'focusin', target: this, preventDefault() {}, stopPropagation() {} }, true);
  };
  proto.blur = function blur() {
    if (document.activeElement === this) {
      document.activeElement = null;
      this.dispatchEvent({ type: 'blur', target: this, preventDefault() {}, stopPropagation() {} });
    }
  };
  proto.matches = function matches(selector) {
    const tag = String(this.tagName ?? '').toLowerCase();
    return selector.split(',').some((raw) => {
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
      for (const cls of classes) if (!this.classList?.contains(cls)) return false;
      for (const [name, expected] of attrs) {
        const actual = this.getAttribute?.(name);
        if (actual == null) return false;
        if (expected !== null && actual !== expected) return false;
      }
      return Boolean(wantTag || classes.length || attrs.length);
    });
  };
  proto.closest = function closest(selector) {
    for (let cur = this; cur; cur = cur.parentNode) {
      if (cur.matches?.(selector)) return cur;
    }
    return null;
  };
  proto.querySelectorAll = function querySelectorAll(selector) {
    return findAll(this, (node) => node !== this && node.matches?.(selector));
  };
  proto.querySelector = function querySelector(selector) {
    return this.querySelectorAll(selector)[0] ?? null;
  };
  document.querySelectorAll = (selector) => body.querySelectorAll(selector);
  document.querySelector = (selector) => body.querySelector(selector);
  const origGetById = document.getElementById?.bind(document);
  document.getElementById = (id) => origGetById?.(id) ?? findAll(body, (n) => n.id === id)[0] ?? null;
  proto.setPointerCapture = () => {};
  proto.releasePointerCapture = () => {};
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
}

function makeFixture({ withStage = true, readOnly = false } = {}) {
  const stageEl = withStage ? document.createElement('div') : null;
  if (stageEl) {
    stageEl.classList.add('h3c-stage');
    document.body.append(stageEl);
  }
  const patches = [
    {
      id: 'p_ai',
      kind: 'ai_chunk',
      in_frame: 10,
      out_frame: 40,
      prompt: 'Replace sign',
      audio_mode: 'keep_original',
      bypass: false,
    },
    {
      id: 'p_other',
      kind: 'ai_chunk',
      in_frame: 40,
      out_frame: 70,
      prompt: 'Second patch',
      audio_mode: 'keep_original',
      bypass: false,
    },
    {
      id: 'p_aud',
      kind: 'audio_patch',
      in_frame: 0,
      out_frame: 10,
      audio_mode: 'mute',
    },
  ];
  const clip = { id: 'b1', frames: 90, patches };
  const state = {
    version: 1,
    prompt: '',
    boxes: [clip],
    settings: { width: 640, height: 360 },
  };
  const editor = {
    state,
    readOnly: readOnly ? ['unknown-feature-1'] : [],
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
  const studio = withStage ? { stage: stageEl, editor, refresh: () => {} } : null;
  return { stageEl, editor, studio, clip };
}

function keyEvent(key, extra = {}) {
  let prevented = false;
  let stopped = false;
  let immediateStopped = false;
  return {
    type: 'keydown',
    key,
    shiftKey: false,
    ctrlKey: false,
    metaKey: false,
    altKey: false,
    ...extra,
    preventDefault() { prevented = true; },
    stopPropagation() { stopped = true; },
    stopImmediatePropagation() { immediateStopped = true; },
    get defaultPrevented() { return prevented; },
    get propagationStopped() { return stopped; },
    get immediatePropagationStopped() { return immediateStopped; },
  };
}

test('mask editor transfers focus on open, supports Arrow/Space/Enter keyboard painting without polluting mask canvas, and restores focus on Escape', async () => {
  setupMaskTestDom();
  const { PatchInspector } = await import('../../web/h3c_patch_inspector.mjs');
  const { stageEl, editor, studio } = makeFixture({ withStage: true });

  const inspector = new PatchInspector({ editor, studio });
  document.body.append(inspector.root);
  inspector.show('b1', 'p_ai');

  // Shared focus stylesheet injected via ensureFocusStyle
  assert.ok(document.getElementById('h3c-focus-style'), 'ensureFocusStyle must inject shared focus stylesheet');

  // Open from maskToggleBtn
  inspector.maskToggleBtn.focus();
  assert.equal(document.activeElement, inspector.maskToggleBtn);
  inspector.maskToggleBtn.click();

  assert.equal(inspector._maskOpen, true);
  assert.equal(inspector._maskOverlayEl.parentNode, stageEl);

  // Focus moves into the overlay toolbar (active tool button: Brush)
  const brushBtn = inspector._maskOverlayToolButtons.get('brush');
  assert.equal(document.activeElement, brushBtn, 'openMaskEditor must move focus to active tool button in overlay bar');

  // Canvas accessibility attributes & polite live region
  const canvas = inspector._maskCanvasEl;
  assert.equal(canvas.tabIndex, 0);
  assert.equal(canvas.getAttribute('tabindex'), '0');
  assert.equal(canvas.getAttribute('role'), 'application');
  assert.equal(canvas.getAttribute('aria-roledescription'), 'interactive spatial mask canvas');
  const descId = canvas.getAttribute('aria-describedby');
  assert.ok(descId && document.getElementById(descId), 'canvas aria-describedby must reference instructions element');
  const liveEl = inspector._maskOverlayEl.querySelector('[aria-live="polite"]');
  assert.ok(liveEl, 'overlay must include a polite aria-live status region');

  // Focus canvas -> reticle draws on separate reticle canvas, never on exportable mask canvas
  canvas._ops.length = 0;
  inspector._maskReticleCanvasEl._ops.length = 0;
  canvas.focus();
  assert.equal(inspector._maskCanvasFocused, true);
  assert.equal(canvas._ops.length, 0, 'focusing canvas must not draw reticle onto exportable mask canvas');
  assert.ok(
    inspector._maskReticleCanvasEl._ops.some(([op]) => op === 'stroke'),
    'reticle must draw onto dedicated non-exported reticle canvas while focused',
  );
  assert.match(liveEl.textContent, /Mask canvas focused/i);

  // Fine Arrow move (8px) and coarse Shift+Arrow move (32px)
  const start = { ...inspector._maskCursor };
  const evRight = keyEvent('ArrowRight');
  canvas.dispatchEvent(evRight);
  assert.equal(evRight.defaultPrevented, true);
  assert.equal(inspector._maskCursor.x, start.x + 8);
  assert.equal(inspector._maskCursor.y, start.y);

  const evShiftUp = keyEvent('ArrowUp', { shiftKey: true });
  canvas.dispatchEvent(evShiftUp);
  assert.equal(inspector._maskCursor.x, start.x + 8);
  assert.equal(inspector._maskCursor.y, start.y - 32);

  // Space paints a brush dab at cursor
  const evSpace = keyEvent(' ');
  canvas.dispatchEvent(evSpace);
  assert.equal(evSpace.defaultPrevented, true);
  assert.equal(inspector._maskDirty, true);
  assert.equal(inspector._maskStrokes.length, 1);
  assert.equal(inspector._maskStrokes[0].tool, 'brush');
  assert.deepEqual(inspector._maskStrokes[0].points, [{ x: start.x + 8, y: start.y - 32 }]);
  assert.match(liveEl.textContent, /Painted brush dab/i);

  // Enter starts continuous stroke painting and subsequent Arrow extends it; second Enter stops it
  canvas.dispatchEvent(keyEvent('Enter'));
  assert.equal(inspector._maskKeyStrokeActive, true);
  assert.equal(inspector._maskStrokes.length, 2);
  canvas.dispatchEvent(keyEvent('ArrowDown'));
  assert.equal(inspector._maskStrokes[1].points.length, 2);
  assert.deepEqual(inspector._maskStrokes[1].points[1], { x: start.x + 8, y: start.y - 24 });
  canvas.dispatchEvent(keyEvent('Enter'));
  assert.equal(inspector._maskKeyStrokeActive, false);
  assert.match(liveEl.textContent, /Stopped continuous brush stroke/i);

  // Escape while dirty reveals the inline unsaved confirmation strip and keeps focus inside the overlay
  const esc = keyEvent('Escape', { target: canvas });
  document.dispatchDocEvent(esc, true);
  assert.equal(esc.defaultPrevented, true);
  assert.equal(inspector._maskOpen, true, 'Escape on dirty mask must keep overlay open and prompt');
  assert.equal(inspector._maskConfirmEl.hidden, false, 'inline confirmation strip must be visible');
  assert.equal(inspector._maskOverlayEl.contains(document.activeElement), true, 'focus must remain inside mask overlay');
  assert.equal(document.activeElement, inspector._maskConfirmSaveBtn);

  // Second Escape dismisses the confirmation strip and returns focus inside the overlay
  const escDismiss = keyEvent('Escape', { target: inspector._maskConfirmSaveBtn });
  document.dispatchDocEvent(escDismiss, true);
  assert.equal(inspector._maskOpen, true);
  assert.equal(inspector._maskConfirmEl.hidden, true);
  assert.equal(document.activeElement, canvas, 'Escape on confirmation strip must restore focus to canvas');

  // Escape again -> Discard closes overlay and restores focus to maskToggleBtn
  document.dispatchDocEvent(keyEvent('Escape', { target: canvas }), true);
  assert.equal(inspector._maskConfirmEl.hidden, false);
  const discardBtn = buttonNamed(inspector._maskOverlayEl, 'Discard');
  assert.ok(discardBtn, 'Discard button must exist in confirmation strip');
  discardBtn.click();
  assert.equal(inspector._maskOpen, false);
  assert.equal(inspector._maskOverlayEl.parentNode, null);
  assert.equal(document.activeElement, inspector.maskToggleBtn, 'Discard dismissal must restore focus to maskToggleBtn');
});

test('mask editor supports numeric rectangle inputs and quick region presets without dragging', async () => {
  setupMaskTestDom();
  const { PatchInspector } = await import('../../web/h3c_patch_inspector.mjs');
  const { editor, studio } = makeFixture({ withStage: true });

  const inspector = new PatchInspector({ editor, studio });
  document.body.append(inspector.root);
  inspector.show('b1', 'p_ai');
  inspector.openMaskEditor();

  const overlay = inspector._maskOverlayEl;
  const liveEl = overlay.querySelector('[aria-live="polite"]');

  // Enter out-of-range values to confirm clamping to canvas bounds (640x360)
  inspector._maskRectInputs.x.value = '80';
  inspector._maskRectInputs.y.value = '50';
  inspector._maskRectInputs.w.value = '50'; // 80% + 50% -> clamped to remaining 20% (128px)
  inspector._maskRectInputs.h.value = '120'; // clamped to 100%, then remaining 50% (180px)
  const applyBtn = buttonNamed(overlay, 'Apply rectangle');
  assert.ok(applyBtn, 'Apply rectangle button must exist in overlay bar');
  applyBtn.click();

  assert.equal(inspector._maskDirty, true);
  assert.equal(inspector._maskStrokes.length, 1);
  assert.deepEqual(inspector._maskStrokes[0], {
    tool: 'rect',
    x: 512,
    y: 180,
    w: 128,
    h: 180,
  });
  assert.match(liveEl.textContent, /Applied rectangle mask/i);

  // Quick region presets: Center, Left half, Right half, Full frame
  for (const [label, expected] of [
    ['Center', { tool: 'rect', x: 160, y: 90, w: 320, h: 180 }],
    ['Left half', { tool: 'rect', x: 0, y: 0, w: 320, h: 360 }],
    ['Right half', { tool: 'rect', x: 320, y: 0, w: 320, h: 360 }],
    ['Full frame', { tool: 'rect', x: 0, y: 0, w: 640, h: 360 }],
  ]) {
    const presetBtn = buttonNamed(overlay, label);
    assert.ok(presetBtn, `Preset button "${label}" must exist`);
    presetBtn.click();
    assert.deepEqual(inspector._maskStrokes.at(-1), expected);
    assert.match(liveEl.textContent, new RegExp(`Applied ${label} mask region`, 'i'));
  }

  inspector.closeMaskEditor({ restoreFocus: false, force: true });
});

test('mask editor ignores Escape when a higher modal layer or open <dialog> is above it, and skips focus restoration on non-user teardown', async () => {
  setupMaskTestDom();
  const { PatchInspector } = await import('../../web/h3c_patch_inspector.mjs');
  const { createModalFocusManager } = await import('../../web/h3c_focus_trap.mjs');
  const { editor, studio } = makeFixture({ withStage: true });

  const inspector = new PatchInspector({ editor, studio });
  document.body.append(inspector.root);
  inspector.show('b1', 'p_ai');
  inspector.maskToggleBtn.focus();
  inspector.openMaskEditor();
  assert.equal(inspector._maskOpen, true);

  // 1. Higher modal layer on active stack blocks Escape
  const topModal = document.createElement('div');
  const topBtn = document.createElement('button');
  topModal.append(topBtn);
  document.body.append(topModal);
  const topManager = createModalFocusManager({ container: topModal, initialFocus: topBtn });
  topManager.activate();

  document.dispatchDocEvent(keyEvent('Escape', { target: topBtn }), true);
  assert.equal(inspector._maskOpen, true, 'Escape must be ignored when another modal focus layer is topmost');
  topManager.deactivate({ restoreFocus: false });
  topModal.remove();

  // 2. Open native <dialog> blocks Escape
  const nativeDialog = document.createElement('dialog');
  nativeDialog.open = true;
  nativeDialog.setAttribute('open', '');
  const dlgBtn = document.createElement('button');
  nativeDialog.append(dlgBtn);
  document.body.append(nativeDialog);

  document.dispatchDocEvent(keyEvent('Escape', { target: dlgBtn }), true);
  assert.equal(inspector._maskOpen, true, 'Escape must be ignored when an open native <dialog> is present');
  nativeDialog.open = false;
  nativeDialog.removeAttribute('open');
  nativeDialog.remove();

  // 3. Non-user teardown via show() (patch switch) must not restore focus to maskToggleBtn
  inspector.show('b1', 'p_other');
  assert.equal(inspector._maskOpen, false);
  assert.notEqual(document.activeElement, inspector.maskToggleBtn, 'Patch switch teardown must not restore focus to maskToggleBtn');

  // 4. Non-user teardown via render() read-only transition must close overlay without restoring focus
  inspector.maskToggleBtn.focus();
  inspector.openMaskEditor();
  assert.equal(inspector._maskOpen, true);
  editor.readOnly = ['unknown-feature-1'];
  inspector.render();
  assert.equal(inspector._maskOpen, false);
  assert.notEqual(document.activeElement, inspector.maskToggleBtn, 'Read-only transition teardown must not restore focus to maskToggleBtn');
});

test('mask editor scopes Ctrl/Cmd+Z, Ctrl/Cmd+Shift+Z, and Ctrl/Cmd+Y to local stroke stack, supports Undo/Redo/Clear buttons, and preserves native undo in numeric inputs', async () => {
  setupMaskTestDom();
  const { PatchInspector } = await import('../../web/h3c_patch_inspector.mjs');
  const { editor, studio } = makeFixture({ withStage: true });

  const inspector = new PatchInspector({ editor, studio });
  document.body.append(inspector.root);
  inspector.show('b1', 'p_ai');
  inspector.openMaskEditor();

  const overlay = inspector._maskOverlayEl;
  const canvas = inspector._maskCanvasEl;
  const liveEl = overlay.querySelector('[aria-live="polite"]');
  const undoBtn = buttonNamed(overlay, 'Undo');
  const redoBtn = buttonNamed(overlay, 'Redo');
  const clearBtn = buttonNamed(overlay, 'Clear');
  assert.ok(undoBtn, 'Undo button must exist in primary toolbar row');
  assert.ok(redoBtn, 'Redo button must exist in primary toolbar row');
  assert.ok(clearBtn, 'Clear button must exist in primary toolbar row');

  // Initially Undo, Redo, and Clear are disabled, and Unsaved changes badge is hidden
  assert.equal(undoBtn.disabled, true);
  assert.equal(redoBtn.disabled, true);
  assert.equal(clearBtn.disabled, true);
  assert.equal(inspector._maskUnsavedEl.hidden, true);

  // Pressing Ctrl+Z on an empty stack still intercepts & stops propagation so Studio timeline undo never runs
  const emptyUndo = keyEvent('z', { ctrlKey: true, target: canvas });
  document.dispatchDocEvent(emptyUndo, true);
  assert.equal(emptyUndo.defaultPrevented, true);
  assert.equal(emptyUndo.propagationStopped, true);
  assert.equal(emptyUndo.immediatePropagationStopped, true);
  assert.equal(inspector._maskStrokes.length, 0);

  // Paint brush stroke + preset rectangle
  canvas.dispatchEvent({ type: 'pointerdown', clientX: 50, clientY: 50, pointerId: 1, button: 0, preventDefault() {} });
  canvas.dispatchEvent({ type: 'pointerup', clientX: 80, clientY: 80, pointerId: 1, preventDefault() {} });
  assert.equal(inspector._maskStrokes.length, 1);
  assert.equal(inspector._maskDirty, true);
  assert.equal(undoBtn.disabled, false);
  assert.equal(redoBtn.disabled, true);
  assert.equal(clearBtn.disabled, false);
  assert.equal(inspector._maskUnsavedEl.hidden, false);

  buttonNamed(overlay, 'Center').click();
  assert.equal(inspector._maskStrokes.length, 2);

  // Ctrl+Z undoes preset rectangle, enables Redo, and announces politely
  const ctrlZ = keyEvent('z', { ctrlKey: true, target: canvas });
  document.dispatchDocEvent(ctrlZ, true);
  assert.equal(ctrlZ.defaultPrevented, true);
  assert.equal(inspector._maskStrokes.length, 1);
  assert.equal(inspector._maskRedoStrokes.length, 1);
  assert.equal(redoBtn.disabled, false);
  assert.match(liveEl.textContent, /Undid rectangle stroke/i);

  // Ctrl+Shift+Z redoes preset rectangle
  const ctrlShiftZ = keyEvent('z', { ctrlKey: true, shiftKey: true, target: canvas });
  document.dispatchDocEvent(ctrlShiftZ, true);
  assert.equal(ctrlShiftZ.defaultPrevented, true);
  assert.equal(inspector._maskStrokes.length, 2);
  assert.equal(inspector._maskRedoStrokes.length, 0);
  assert.equal(redoBtn.disabled, true);
  assert.match(liveEl.textContent, /Redid rectangle stroke/i);

  // Undo button + Ctrl+Y redo
  undoBtn.click();
  assert.equal(inspector._maskStrokes.length, 1);
  const ctrlY = keyEvent('y', { ctrlKey: true, target: canvas });
  document.dispatchDocEvent(ctrlY, true);
  assert.equal(ctrlY.defaultPrevented, true);
  assert.equal(inspector._maskStrokes.length, 2);

  // Painting a new stroke clears the redo stack
  undoBtn.click();
  assert.equal(inspector._maskRedoStrokes.length, 1);
  buttonNamed(overlay, 'Left half').click();
  assert.equal(inspector._maskRedoStrokes.length, 0);
  assert.equal(redoBtn.disabled, true);

  // Reversible Clear pushes a clear entry; Undo restores prior strokes
  clearBtn.click();
  assert.equal(inspector._maskStrokes.at(-1)?.tool, 'clear');
  assert.equal(inspector._computeMaskBbox(), null);
  assert.equal(clearBtn.disabled, true);
  undoBtn.click();
  assert.equal(inspector._maskStrokes.length, 2);
  assert.ok(inspector._computeMaskBbox() != null, 'Undo after Clear must restore cleared strokes');
  assert.match(liveEl.textContent, /Undid canvas clear/i);

  // Native browser undo is preserved inside numeric rectangle inputs (X%, Y%, W%, H%)
  const xInput = inspector._maskRectInputs.x;
  xInput.focus();
  const inputUndo = keyEvent('z', { ctrlKey: true, target: xInput });
  document.dispatchDocEvent(inputUndo, true);
  assert.equal(inputUndo.defaultPrevented, false, 'Ctrl+Z inside X% numeric input must preserve native browser undo');
  assert.equal(inspector._maskStrokes.length, 2, 'Ctrl+Z inside X% numeric input must not undo canvas strokes');

  // Undoing all strokes returns _maskDirty to false and hides Unsaved changes
  undoBtn.click();
  undoBtn.click();
  assert.equal(inspector._maskStrokes.length, 0);
  assert.equal(inspector._maskDirty, false);
  assert.equal(inspector._maskUnsavedEl.hidden, true);
  assert.equal(undoBtn.disabled, true);

  // Clean Done closes immediately without confirmation strip
  buttonNamed(overlay, 'Done').click();
  assert.equal(inspector._maskOpen, false);
});

test('mask editor dirty Done and patch switching show inline confirmation strip with Save and close, Discard, and Keep editing', async () => {
  setupMaskTestDom();
  const { PatchInspector } = await import('../../web/h3c_patch_inspector.mjs');
  const { editor, studio, clip } = makeFixture({ withStage: true });

  let uploadCalls = 0;
  editor.host.uploadPatchMask = async () => {
    uploadCalls += 1;
    return { filename: `saved_mask_${uploadCalls}.png`, subfolder: 'h3_previews', type: 'output' };
  };

  const inspector = new PatchInspector({ editor, studio });
  document.body.append(inspector.root);
  inspector.show('b1', 'p_ai');
  inspector.maskToggleBtn.focus();
  inspector.openMaskEditor();

  const overlay = inspector._maskOverlayEl;
  buttonNamed(overlay, 'Center').click();
  assert.equal(inspector._maskDirty, true);

  // 1. Clicking Done while dirty opens inline confirmation strip; Keep editing keeps strokes
  buttonNamed(overlay, 'Done').click();
  assert.equal(inspector._maskOpen, true);
  assert.equal(inspector._maskConfirmEl.hidden, false);
  assert.equal(document.activeElement, inspector._maskConfirmSaveBtn);
  buttonNamed(overlay, 'Keep editing').click();
  assert.equal(inspector._maskOpen, true);
  assert.equal(inspector._maskConfirmEl.hidden, true);
  assert.equal(inspector._maskStrokes.length, 1);

  // 2. Patch switch while dirty intercepts show() and keeps current target until user decides
  const switched = inspector.show('b1', 'p_other');
  assert.equal(switched, false);
  assert.equal(inspector.target.patchId, 'p_ai');
  assert.equal(inspector._maskOpen, true);
  assert.equal(inspector._maskConfirmEl.hidden, false);

  // Save and close uploads mask on p_ai, closes overlay, and completes switch to p_other
  await inspector._confirmMaskSaveAndClose();
  assert.equal(uploadCalls, 1);
  assert.equal(clip.patches[0].spatial_mask?.file?.filename, 'saved_mask_1.png');
  assert.equal(inspector._maskOpen, false);
  assert.equal(inspector.target.patchId, 'p_other');
});

test('mask editor inline host fallback transfers focus on open and restores focus on Escape', async () => {
  setupMaskTestDom();
  const { PatchInspector } = await import('../../web/h3c_patch_inspector.mjs');
  const { editor } = makeFixture({ withStage: false });

  const inspector = new PatchInspector(editor);
  document.body.append(inspector.root);
  inspector.show('b1', 'p_ai');

  inspector.maskToggleBtn.focus();
  inspector.maskToggleBtn.click();

  assert.equal(inspector._maskOpen, true);
  assert.equal(inspector.maskInlineHostEl.hidden, false);
  assert.equal(inspector._maskOverlayEl.parentNode, inspector.maskInlineHostEl);
  assert.equal(
    document.activeElement,
    inspector._maskOverlayToolButtons.get('brush'),
    'Inline host fallback must still move focus into overlay toolbar',
  );

  document.dispatchDocEvent(keyEvent('Escape', { target: inspector._maskCanvasEl }), true);
  assert.equal(inspector._maskOpen, false);
  assert.equal(inspector.maskInlineHostEl.hidden, true);
  assert.equal(document.activeElement, inspector.maskToggleBtn, 'Inline host Escape must restore focus to maskToggleBtn');
});

test('Save mask + Undo to empty canvas clears fallback bbox and disables Clear (Finding #2)', async () => {
  setupMaskTestDom();
  const { PatchInspector } = await import('../../web/h3c_patch_inspector.mjs');
  const { editor, studio } = makeFixture({ withStage: true });
  editor.host.uploadPatchMask = async () => ({
    filename: 'saved_base.png',
    subfolder: 'h3_previews',
    type: 'output',
  });

  const inspector = new PatchInspector({ editor, studio });
  document.body.append(inspector.root);
  inspector.show('b1', 'p_ai');
  inspector.openMaskEditor();

  inspector.applyMaskRectPercent(25, 25, 50, 50, 'Center');
  assert.equal(inspector._maskOverlayClearBtn.disabled, false);

  await inspector.saveSpatialMask();
  assert.equal(inspector._maskDirty, false);
  assert.equal(inspector._maskBaseBbox, null, 'canvas base-mask save must not overwrite _maskBaseBbox while strokes remain live');

  assert.equal(inspector.undoMaskStroke(), true);
  assert.equal(inspector._maskStrokes.length, 0);
  assert.equal(inspector._hasVisibleMaskContent(), false);
  assert.equal(inspector._maskOverlayClearBtn.disabled, true, 'Clear must be disabled after undoing back to an empty canvas');
  assert.equal(inspector._computeMaskBbox(), null, 'undone stroke bounds must not contaminate fallback bbox');
});

test('Async _loadExistingMaskBase enables overlay Clear when image loads without bbox (Finding #3)', async () => {
  setupMaskTestDom();
  const origImage = globalThis.Image;
  const loadedImages = [];
  globalThis.Image = class FakeImage {
    constructor() {
      this.onload = null;
      this.onerror = null;
      loadedImages.push(this);
    }
    set src(val) {
      this._src = val;
    }
    get src() {
      return this._src;
    }
  };
  try {
    const { PatchInspector } = await import('../../web/h3c_patch_inspector.mjs');
    const { editor, studio, clip } = makeFixture({ withStage: true });
    clip.patches[0].spatial_mask = {
      file: { filename: 'existing_no_bbox.png', subfolder: 'h3_previews', type: 'output' },
      feather_px: 12,
      invert: false,
    };

    const inspector = new PatchInspector({ editor, studio });
    document.body.append(inspector.root);
    inspector.show('b1', 'p_ai');
    inspector.openMaskEditor();

    assert.equal(loadedImages.length, 1);
    assert.equal(inspector._maskOverlayClearBtn.disabled, true, 'Clear starts disabled before base image finishes loading');

    loadedImages[0].onload();
    assert.equal(inspector._maskOverlayClearBtn.disabled, false, 'Clear must flip enabled once async base image loads');
  } finally {
    globalThis.Image = origImage;
  }
});

test('undoMaskStroke and redoMaskStroke respect readOnly mode (Finding #4)', async () => {
  setupMaskTestDom();
  const { PatchInspector } = await import('../../web/h3c_patch_inspector.mjs');
  const { editor, studio } = makeFixture({ withStage: true });

  const inspector = new PatchInspector({ editor, studio });
  document.body.append(inspector.root);
  inspector.show('b1', 'p_ai');
  inspector.openMaskEditor();

  inspector.applyMaskRectPercent(25, 25, 50, 50, 'Center');
  inspector.applyMaskRectPercent(0, 0, 50, 100, 'Left half');
  assert.equal(inspector.undoMaskStroke(), true);
  assert.equal(inspector._maskStrokes.length, 1);
  assert.equal(inspector._maskRedoStrokes.length, 1);

  editor.readOnly = ['unknown-feature'];
  assert.equal(inspector.undoMaskStroke(), false, 'undoMaskStroke must be blocked in readOnly mode');
  assert.equal(inspector.redoMaskStroke(), false, 'redoMaskStroke must be blocked in readOnly mode');
  assert.equal(inspector._maskStrokes.length, 1);
  assert.equal(inspector._maskRedoStrokes.length, 1);
});

test('Mask keyframe actions route through unsaved-changes guard when mask is dirty (Finding #5)', async () => {
  setupMaskTestDom();
  const { PatchInspector } = await import('../../web/h3c_patch_inspector.mjs');
  const { editor, studio, clip } = makeFixture({ withStage: true });
  clip.patches[0].spatial_mask = {
    file: { filename: 'base.png', subfolder: 'h3_previews', type: 'output' },
    feather_px: 12,
    invert: false,
    keyframes: [
      { frame: 10, tx: 0, ty: 0, sx: 1, sy: 1, rot_deg: 0 },
      { frame: 25, tx: 0.1, ty: 0, sx: 1, sy: 1, rot_deg: 0 },
    ],
  };

  const inspector = new PatchInspector({ editor, studio });
  document.body.append(inspector.root);
  inspector.show('b1', 'p_ai');
  inspector.openMaskEditor();

  // 1. paintMaskKeyframe while dirty prompts instead of silently wiping strokes
  inspector.applyMaskRectPercent(25, 25, 50, 50, 'Center');
  assert.equal(inspector._maskDirty, true);
  assert.equal(inspector.paintMaskKeyframe(10), null);
  assert.equal(inspector._maskConfirmEl.hidden, false);
  assert.equal(inspector._maskStrokes.length, 1);
  assert.equal(inspector._maskSaveTargetFrame, null);

  // Discard completes switching into keyframe 10 paint mode
  inspector._confirmMaskDiscardAndClose();
  assert.equal(inspector._maskOpen, true);
  assert.equal(inspector._maskSaveTargetFrame, 10);
  assert.equal(inspector._maskDirty, false);

  // 2. selectMaskKeyframe while dirty on keyframe 10 prompts instead of silently wiping strokes
  inspector.applyMaskRectPercent(0, 0, 50, 100, 'Left half');
  assert.equal(inspector._maskDirty, true);
  assert.equal(inspector.selectMaskKeyframe(25), null);
  assert.equal(inspector._maskConfirmEl.hidden, false);
  assert.equal(inspector._maskSaveTargetFrame, 10);
  assert.equal(inspector._maskStrokes.length, 1);

  // Discard completes switching to keyframe 25
  inspector._confirmMaskDiscardAndClose();
  assert.equal(inspector._maskSaveTargetFrame, 25);
  assert.equal(inspector._maskDirty, false);

  // 3. removeMaskKeyframe on active dirty keyframe 25 prompts instead of silently removing/wiping
  inspector.applyMaskRectPercent(50, 0, 50, 100, 'Right half');
  assert.equal(inspector._maskDirty, true);
  assert.equal(inspector.removeMaskKeyframe(25), null);
  assert.equal(inspector._maskConfirmEl.hidden, false);
  assert.equal(clip.patches[0].spatial_mask.keyframes.length, 2, 'keyframe must not be removed until guard is confirmed');
  assert.equal(inspector._maskStrokes.length, 1);

  // Discard completes removing keyframe 25 and falls back to keyframe 10
  inspector._confirmMaskDiscardAndClose();
  assert.equal(clip.patches[0].spatial_mask.keyframes.length, 1);
  assert.equal(clip.patches[0].spatial_mask.keyframes[0].frame, 10);
  assert.equal(inspector._maskSaveTargetFrame, 10);
});

test('Inline confirmation strip uses role=group and in-place point append invalidates _maskSavedDepth (Findings #6 & #7)', async () => {
  setupMaskTestDom();
  const { PatchInspector } = await import('../../web/h3c_patch_inspector.mjs');
  const { editor, studio } = makeFixture({ withStage: true });
  editor.host.uploadPatchMask = async () => ({
    filename: 'saved_in_place.png',
    subfolder: 'h3_previews',
    type: 'output',
  });

  const inspector = new PatchInspector({ editor, studio });
  document.body.append(inspector.root);
  inspector.show('b1', 'p_ai');
  inspector.openMaskEditor();

  // Finding #6: non-modal inline confirmation strip uses role="group"
  assert.equal(inspector._maskConfirmEl.getAttribute('role'), 'group');

  // Finding #7: start continuous keyboard stroke, save while active, append in-place via ArrowRight,
  // then push another stroke and undo it -> must remain dirty because stroke #1 was mutated after save
  inspector._maskCanvasEl.focus();
  inspector._maskCanvasEl.dispatchEvent(keyEvent('Enter', { target: inspector._maskCanvasEl }));
  assert.equal(inspector._maskKeyStrokeActive, true);
  assert.equal(inspector._maskStrokes.length, 1);

  await inspector.saveSpatialMask();
  assert.equal(inspector._maskDirty, false);
  assert.equal(inspector._maskSavedDepth, 1);

  inspector._maskCanvasEl.dispatchEvent(keyEvent('ArrowRight', { target: inspector._maskCanvasEl }));
  assert.equal(inspector._maskSavedDepth, -1, 'in-place point append must invalidate _maskSavedDepth');
  assert.equal(inspector._maskDirty, true);

  inspector.applyMaskRectPercent(25, 25, 50, 50, 'Center');
  assert.equal(inspector._maskStrokes.length, 2);
  inspector.undoMaskStroke();
  assert.equal(inspector._maskStrokes.length, 1);
  assert.equal(inspector._maskDirty, true, 'undoing back to mutated stroke #1 must stay dirty');
});

