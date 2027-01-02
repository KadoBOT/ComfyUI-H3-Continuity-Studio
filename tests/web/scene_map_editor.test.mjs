import assert from 'node:assert/strict';
import test from 'node:test';
import {findAll, installDom} from './fake_dom.mjs';

installDom();
const context = new Proxy(function () {}, {get: (target, key) => key === 'measureText' ? () => ({width: 10}) : context, apply: () => context});
const create = document.createElement;
document.createElement = tag => Object.assign(create(tag), {
  getContext: () => context, getBoundingClientRect: () => ({left: 0, top: 0, width: 200, height: 100}), focus() {},
});
globalThis.window = {devicePixelRatio: 1};
globalThis.Image = class { set src(value) { this.url = value; } };
const {SceneMapEditor} = await import('../../web/h3c_scene_map_editor.mjs');

const api = {apiURL: path => path, fetchApi: async () => ({json: async () => ({images: ['maps/yard.png']})})};
const LAYOUT = {width: 2000, height: 1000, markers: [{id: 'm7', x: 0.2, y: 0.5, label: 'STRAY'}],
  camera: {x: 0.5, y: 0.9, tx: 0.5, ty: 0.4}};
const press = (x, y) => ({button: 0, clientX: x, clientY: y, pointerId: 1, preventDefault() {}, stopPropagation() {}});

function editor(options = {}) {
  const reported = [];
  const made = new SceneMapEditor({api, layout: LAYOUT, onLayout: layout => reported.push(layout), ...options});
  return {made, reported};
}

test('an edit reports the whole layout with marker ids kept', () => {
  const {made, reported} = editor();
  const legend = findAll(made.root, node => node.tagName === 'INPUT' && node.type === 'checkbox')[0];
  legend.checked = false;
  legend.fire('change');
  assert.equal(reported.length, 1);
  assert.equal(reported[0].legend.show, false);
  assert.deepEqual(reported[0].markers.map(marker => marker.id), ['m7']);
});

test('setLayout replaces the layout silently and keeps the selected marker', () => {
  const {made, reported} = editor();
  made.select({kind: 'marker', index: 0});
  made.setLayout({...LAYOUT, markers: [{id: 'm1', x: 0.9, y: 0.1}, {id: 'm7', x: 0.3, y: 0.3}]},
    {notice: 'Shared with clip 1\'s end', ghost: LAYOUT});
  assert.equal(reported.length, 0);
  assert.deepEqual(made.selected, {kind: 'marker', index: 1});
  assert.equal(made.notice.textContent, 'Shared with clip 1\'s end');
  assert.equal(made.ghost.markers[0].id, 'm7');
  made.setLayout(LAYOUT, {notice: ''});
  assert.equal(made.notice.textContent, '');
});

test('decorate adds to the marker panel of the selected marker', () => {
  const seen = [];
  const {made} = editor({decorate: (panel, marker) => { seen.push(marker.id); panel.append(document.createElement('select')); }});
  made.select({kind: 'marker', index: 0});
  assert.deepEqual(seen, ['m7']);
  assert.equal(findAll(made.panel, node => node.tagName === 'SELECT').length, 1);
});

test('a new marker takes its id from markerId', () => {
  const {made, reported} = editor({markerId: () => 'm42'});
  made.mode = 'marker';
  made.pointerDown(press(150, 20));
  made.pointerUp(press(150, 20));
  assert.deepEqual(reported.at(-1).markers.map(marker => marker.id), ['m7', 'm42']);
});

test('choosing a picture reports it; setImage does not', () => {
  const names = [];
  const {made} = editor({onImage: name => names.push(name)});
  made.setImage('maps/a.png');
  assert.deepEqual(names, []);
  made.chooseImage('maps/b.png');
  assert.deepEqual(names, ['maps/b.png']);
  assert.equal(made.image, 'maps/b.png');
});

function keyEvent(key, extra = {}) {
  let prevented = false, stopped = false;
  return {
    key,
    shiftKey: false,
    ...extra,
    preventDefault() { prevented = true; },
    stopPropagation() { stopped = true; },
    get prevented() { return prevented; },
    get stopped() { return stopped; },
  };
}

function inputByLabel(root, labelText) {
  const label = findAll(root, node => node.tagName === 'LABEL' && node.textContent.trim().startsWith(labelText))[0];
  assert.ok(label, `expected label starting with "${labelText}"`);
  const control = findAll(label, node => node.tagName === 'INPUT' || node.tagName === 'SELECT')[0];
  assert.ok(control, `expected input/select inside "${labelText}" label`);
  return control;
}

test('canvas exposes ARIA semantics, live region, summary, and focus-visible ring CSS', () => {
  const {made} = editor();
  const styleNode = document.getElementById('h3csm-style');
  assert.ok(styleNode);
  assert.equal(styleNode.textContent.includes('.h3csm-stage canvas{width:100%;height:100%;display:block;outline:none'), false);
  assert.ok(styleNode.textContent.includes('.h3csm-stage canvas:focus-visible{outline:var(--h3c-focus-width) solid var(--h3c-focus-color);outline-offset:var(--h3c-focus-offset-inset)}'));

  assert.equal(made.canvas.getAttribute('role'), 'application');
  assert.equal(made.canvas.getAttribute('aria-roledescription'), 'interactive scene map');
  assert.ok(made.canvas.getAttribute('aria-label'));
  const describedBy = made.canvas.getAttribute('aria-describedby');
  assert.ok(describedBy);
  assert.equal(made.summary.id, describedBy);
  assert.match(made.summary.textContent, /Mode: Move/);
  assert.match(made.summary.textContent, /Camera at 50%, 90% aiming at 50%, 40%/);
  assert.match(made.summary.textContent, /1 marker/);
  assert.equal(made.liveStatus.getAttribute('aria-live'), 'polite');
  assert.equal(made.root.getAttribute('role'), null);
});

test('keyboard Enter and Space place markers and camera at center and announce', () => {
  const {made, reported} = editor({layout: {width: 2000, height: 1000, markers: [], camera: null}, markerId: () => 'm99'});
  made.mode = 'marker';
  made.renderTools();
  const addEv = keyEvent('Enter');
  made.keyDown(addEv);
  assert.equal(addEv.prevented, true);
  assert.equal(reported.length, 1);
  assert.equal(reported[0].markers.length, 1);
  assert.equal(reported[0].markers[0].id, 'm99');
  assert.deepEqual([reported[0].markers[0].x, reported[0].markers[0].y], [0.5, 0.5]);
  assert.match(made.liveStatus.textContent, /Added/);

  made.mode = 'camera';
  made.renderTools();
  const camEv = keyEvent(' ');
  made.keyDown(camEv);
  assert.equal(camEv.prevented, true);
  assert.equal(made.mode, 'move');
  assert.ok(reported.at(-1).camera);
  assert.deepEqual([reported.at(-1).camera.x, reported.at(-1).camera.y], [0.5, 0.5]);
  assert.deepEqual(made.selected, {kind: 'camera'});
  assert.match(made.liveStatus.textContent, /Placed/);
});

test('arrow keys nudge selected marker, camera, and target with Shift fine step and clamping', () => {
  const {made, reported} = editor();
  made.select({kind: 'marker', index: 0});

  const right = keyEvent('ArrowRight');
  made.keyDown(right);
  assert.equal(right.prevented, true);
  assert.ok(Math.abs(reported.at(-1).markers[0].x - 0.22) < 1e-9);
  assert.match(made.liveStatus.textContent, /22%, 50%/);

  const fineUp = keyEvent('ArrowUp', {shiftKey: true});
  made.keyDown(fineUp);
  assert.ok(Math.abs(reported.at(-1).markers[0].y - 0.495) < 1e-9);

  // Clamping at 0
  made.layout.markers[0].x = 0.01;
  made.keyDown(keyEvent('ArrowLeft'));
  assert.equal(reported.at(-1).markers[0].x, 0);

  // Camera and aim target nudging + non-zero offset when coinciding
  made.layout.camera = {x: 0.5, y: 0.52, tx: 0.5, ty: 0.5, fov: 55, height: 1.5, label: 'CAMERA', color: '#ffffff'};
  made.select({kind: 'camera'});
  made.keyDown(keyEvent('ArrowUp'));
  const cam = reported.at(-1).camera;
  assert.equal(cam.x, 0.5);
  assert.equal(cam.y, 0.5);
  assert.ok(cam.tx !== cam.x || cam.ty !== cam.y, 'camera target must stay separated from camera position');

  made.select({kind: 'target'});
  const beforeTx = made.layout.camera.tx;
  made.keyDown(keyEvent('ArrowRight'));
  assert.ok(Math.abs(reported.at(-1).camera.tx - (beforeTx + 0.02)) < 1e-9);
});

test('keyboard cycling with brackets wraps and Tab/Shift+Tab releases at boundaries', () => {
  const {made} = editor();
  // Items: marker 0, camera, target
  const tab1 = keyEvent('Tab');
  made.keyDown(tab1);
  assert.equal(tab1.prevented, true);
  assert.deepEqual(made.selected, {kind: 'marker', index: 0});

  const tab2 = keyEvent('Tab');
  made.keyDown(tab2);
  assert.equal(tab2.prevented, true);
  assert.deepEqual(made.selected, {kind: 'camera'});

  const tab3 = keyEvent('Tab');
  made.keyDown(tab3);
  assert.equal(tab3.prevented, true);
  assert.deepEqual(made.selected, {kind: 'target'});

  // At last item, Tab releases focus to the browser
  const tab4 = keyEvent('Tab');
  made.keyDown(tab4);
  assert.equal(tab4.prevented, false);

  // Shift+Tab steps backward and releases at first item
  const stab1 = keyEvent('Tab', {shiftKey: true});
  made.keyDown(stab1);
  assert.equal(stab1.prevented, true);
  assert.deepEqual(made.selected, {kind: 'camera'});

  const stab2 = keyEvent('Tab', {shiftKey: true});
  made.keyDown(stab2);
  assert.equal(stab2.prevented, true);
  assert.deepEqual(made.selected, {kind: 'marker', index: 0});

  const stab3 = keyEvent('Tab', {shiftKey: true});
  made.keyDown(stab3);
  assert.equal(stab3.prevented, false);

  // Brackets wrap around
  made.keyDown(keyEvent('['));
  assert.deepEqual(made.selected, {kind: 'target'});
  made.keyDown(keyEvent(']'));
  assert.deepEqual(made.selected, {kind: 'marker', index: 0});

  // Escape clears selection, Delete removes selected item
  made.keyDown(keyEvent('Escape'));
  assert.equal(made.selected, null);
  assert.match(made.liveStatus.textContent, /cleared/i);

  made.select({kind: 'marker', index: 0});
  made.keyDown(keyEvent('Delete'));
  assert.equal(made.layout.markers.length, 0);
  assert.match(made.liveStatus.textContent, /Removed/);
});

test('single-pointer item picker and coordinate inputs edit marker and camera without dragging', () => {
  const {made, reported} = editor();
  const picker = inputByLabel(made.root, 'Selected item');
  assert.equal(picker, made.itemSelect);
  assert.deepEqual(picker.options.map(option => option.value), ['', 'marker:0', 'camera', 'target']);

  picker.value = 'marker:0';
  picker.fire('change');
  assert.deepEqual(made.selected, {kind: 'marker', index: 0});

  const xInput = inputByLabel(made.panel, 'X %');
  const yInput = inputByLabel(made.panel, 'Y %');
  assert.equal(Number(xInput.value), 20);
  assert.equal(Number(yInput.value), 50);
  xInput.value = '75';
  xInput.fire('input');
  assert.equal(reported.at(-1).markers[0].x, 0.75);

  // Calling setLayout with the same layout leaves the panel untouched (preserves focus)
  const panelChildrenBefore = [...made.panel.childNodes];
  made.setLayout(reported.at(-1));
  assert.deepEqual(made.panel.childNodes, panelChildrenBefore);

  // Camera coordinate inputs
  picker.value = 'camera';
  picker.fire('change');
  assert.deepEqual(made.selected, {kind: 'camera'});
  const camX = inputByLabel(made.panel, 'X %');
  const camY = inputByLabel(made.panel, 'Y %');
  const aimX = inputByLabel(made.panel, 'Aim X %');
  const aimY = inputByLabel(made.panel, 'Aim Y %');
  assert.deepEqual([Number(camX.value), Number(camY.value), Number(aimX.value), Number(aimY.value)], [50, 90, 50, 40]);

  aimX.value = '50';
  aimX.fire('input');
  aimY.value = '90';
  aimY.fire('input');
  const cam = reported.at(-1).camera;
  assert.ok(cam.tx !== cam.x || cam.ty !== cam.y, 'numeric input must keep camera and aim separated');
});

test('toolbar controls have accessible labels, groups, color names, and aria-pressed states', () => {
  const {made} = editor();
  // Map select wrapped in <label>
  const mapSelect = inputByLabel(made.root, 'Map');
  assert.equal(mapSelect, made.imageSelect);

  // Legend position and custom color input have aria-label
  assert.equal(made.legendPosition.getAttribute('aria-label'), 'Legend position');
  assert.equal(made.colorInput.getAttribute('aria-label'), 'Custom marker color');

  // Groups for mode, icon, and color
  const groups = findAll(made.root, node => node.getAttribute('role') === 'group');
  const groupLabels = groups.map(node => node.getAttribute('aria-label'));
  assert.ok(groupLabels.includes('Map edit mode'));
  assert.ok(groupLabels.includes('Marker icon'));
  assert.ok(groupLabels.includes('Marker color'));

  // Icon buttons: nested canvas aria-hidden and button aria-pressed
  for (const button of made.iconButtons) {
    assert.equal(button.firstChild.getAttribute('aria-hidden'), 'true');
    assert.ok(button.getAttribute('aria-label'));
    assert.equal(button.getAttribute('aria-pressed'), String(button.dataset.icon === made.icon));
  }
  made.iconButtons[1].click();
  assert.equal(made.iconButtons[1].getAttribute('aria-pressed'), 'true');
  assert.equal(made.iconButtons[0].getAttribute('aria-pressed'), 'false');

  // Color swatches: human-readable names (not hex codes) and aria-pressed
  for (const swatch of made.swatches) {
    assert.equal(swatch.title.startsWith('#'), false, `expected color name instead of hex for ${swatch.dataset.color}`);
    assert.equal(swatch.getAttribute('aria-label'), swatch.title);
    assert.equal(swatch.getAttribute('aria-pressed'), String(swatch.dataset.color === made.color));
  }
  made.swatches[2].click();
  assert.equal(made.swatches[2].getAttribute('aria-pressed'), 'true');
  assert.equal(made.swatches[0].getAttribute('aria-pressed'), 'false');
});

function instrumentCanvas(canvas, getRect) {
  let width = canvas.width;
  let height = canvas.height;
  const counts = {widthSets: 0, heightSets: 0, rectCalls: 0};
  Object.defineProperty(canvas, 'width', {
    get: () => width,
    set: value => { counts.widthSets++; width = value; },
    configurable: true,
  });
  Object.defineProperty(canvas, 'height', {
    get: () => height,
    set: value => { counts.heightSets++; height = value; },
    configurable: true,
  });
  canvas.getBoundingClientRect = () => {
    counts.rectCalls++;
    return getRect();
  };
  return counts;
}

function mockRaf(t) {
  const origRaf = globalThis.requestAnimationFrame;
  const origCancel = globalThis.cancelAnimationFrame;
  let nextId = 1;
  const pending = new Map();
  const cancelled = [];
  globalThis.requestAnimationFrame = callback => {
    const id = nextId++;
    pending.set(id, callback);
    return id;
  };
  globalThis.cancelAnimationFrame = id => {
    cancelled.push(id);
    pending.delete(id);
  };
  t.after(() => {
    if (origRaf === undefined) delete globalThis.requestAnimationFrame;
    else globalThis.requestAnimationFrame = origRaf;
    if (origCancel === undefined) delete globalThis.cancelAnimationFrame;
    else globalThis.cancelAnimationFrame = origCancel;
  });
  return {
    pending,
    cancelled,
    flush() {
      const entries = [...pending.entries()];
      pending.clear();
      for (const [, callback] of entries) callback(16);
      return entries.length;
    },
  };
}

test('120 pointermove drag events avoid canvas reallocations, coalesce draw() per frame, and reuse drag bounds', t => {
  const raf = mockRaf(t);
  const {made, reported} = editor();
  const rect = {left: 0, top: 0, width: 200, height: 100};
  const counts = instrumentCanvas(made.canvas, () => rect);
  let drawCalls = 0;
  const origDraw = made.draw.bind(made);
  made.draw = (...args) => { drawCalls++; return origDraw(...args); };

  // Marker m7 sits at (0.2, 0.5) => (40, 50) on a 200x100 canvas.
  made.pointerDown(press(40, 50));
  assert.equal(made.canvas.width, 200);
  assert.equal(made.canvas.height, 100);

  counts.widthSets = 0;
  counts.heightSets = 0;
  counts.rectCalls = 0;
  drawCalls = 0;

  for (let i = 1; i <= 120; i++) {
    made.pointerMove(press(40 + i * 0.5, 50));
  }

  assert.equal(raf.pending.size, 1, 'multiple pointermove events in one frame should coalesce to a single rAF');
  assert.equal(drawCalls, 0, 'draw() should wait for the scheduled animation frame');
  assert.equal(counts.rectCalls, 0, 'active drag should reuse cached bounds without extra getBoundingClientRect() calls');
  assert.equal(counts.widthSets, 0);
  assert.equal(counts.heightSets, 0);

  raf.flush();
  assert.equal(drawCalls, 1, 'flushing the coalesced frame should execute draw() once');
  assert.equal(counts.rectCalls, 0, 'coalesced draw() during drag should reuse cached bounds');
  assert.equal(counts.widthSets, 0, 'fixed-size canvas must not reallocate width during drag');
  assert.equal(counts.heightSets, 0, 'fixed-size canvas must not reallocate height during drag');
  assert.ok(Math.abs(made.layout.markers[0].x - 0.5) < 1e-9);

  made.pointerUp(press(100, 50));
  assert.equal(reported.length, 1);
  assert.ok(Math.abs(reported[0].markers[0].x - 0.5) < 1e-9);
});

test('pointerUp before scheduled animation frame cancels stale handle and commits final position immediately', t => {
  const raf = mockRaf(t);
  const {made, reported} = editor();
  let drawCalls = 0;
  const origDraw = made.draw.bind(made);
  made.draw = (...args) => { drawCalls++; return origDraw(...args); };

  made.pointerDown(press(40, 50));
  drawCalls = 0;
  made.pointerMove(press(80, 50));
  made.pointerMove(press(120, 50));
  assert.equal(raf.pending.size, 1);
  const [scheduledId] = raf.pending.keys();
  assert.equal(drawCalls, 0);

  made.pointerUp(press(120, 50));
  assert.deepEqual(raf.cancelled, [scheduledId]);
  assert.equal(raf.pending.size, 0);
  assert.equal(drawCalls, 1, 'commit() in pointerUp should draw the final position immediately');
  assert.equal(reported.length, 1);
  assert.ok(Math.abs(reported[0].markers[0].x - 0.6) < 1e-9);
});

test('canvas resize, mid-drag ResizeObserver invalidation, and devicePixelRatio changes update backing dimensions', t => {
  const origObserver = globalThis.ResizeObserver;
  const origDpr = window.devicePixelRatio;
  let observerCallback = null;
  globalThis.ResizeObserver = class {
    constructor(cb) { observerCallback = cb; }
    observe() {}
    disconnect() {}
  };
  t.after(() => {
    if (origObserver === undefined) delete globalThis.ResizeObserver;
    else globalThis.ResizeObserver = origObserver;
    window.devicePixelRatio = origDpr;
  });

  const raf = mockRaf(t);
  let rect = {left: 0, top: 0, width: 200, height: 100};
  const {made} = editor();
  const counts = instrumentCanvas(made.canvas, () => rect);

  made.pointerDown(press(40, 50));
  assert.equal(made.canvas.width, 200);
  assert.equal(made.canvas.height, 100);

  // Resize mid-drag via ResizeObserver
  counts.widthSets = 0;
  counts.heightSets = 0;
  counts.rectCalls = 0;
  rect = {left: 0, top: 0, width: 400, height: 200};
  observerCallback();
  assert.equal(counts.rectCalls, 1, 'ResizeObserver should re-measure getBoundingClientRect() once');
  assert.equal(made.canvas.width, 400);
  assert.equal(made.canvas.height, 200);
  assert.equal(counts.widthSets, 1);
  assert.equal(counts.heightSets, 1);

  // Subsequent drag move reuses the refreshed rect without extra layout reads
  counts.rectCalls = 0;
  made.pointerMove(press(200, 100));
  raf.flush();
  assert.equal(counts.rectCalls, 0);
  assert.ok(Math.abs(made.layout.markers[0].x - 0.5) < 1e-9);
  made.pointerUp(press(200, 100));

  // Changing devicePixelRatio updates backing store once, then stays guarded
  counts.widthSets = 0;
  counts.heightSets = 0;
  window.devicePixelRatio = 2;
  made.draw();
  assert.equal(made.canvas.width, 800);
  assert.equal(made.canvas.height, 400);
  assert.equal(counts.widthSets, 1);
  assert.equal(counts.heightSets, 1);

  made.draw();
  assert.equal(counts.widthSets, 1, 'unchanged size and DPR should not reassign canvas.width');
  assert.equal(counts.heightSets, 1, 'unchanged size and DPR should not reassign canvas.height');
});

test('destroy cancels any pending animation frame', t => {
  const raf = mockRaf(t);
  const {made} = editor();
  let drawCalls = 0;
  const origDraw = made.draw.bind(made);
  made.draw = (...args) => { drawCalls++; return origDraw(...args); };

  made.pointerDown(press(40, 50));
  drawCalls = 0;
  made.pointerMove(press(90, 50));
  assert.equal(raf.pending.size, 1);
  const [[scheduledId, callback]] = raf.pending.entries();

  made.destroy();
  assert.deepEqual(raf.cancelled, [scheduledId]);
  assert.equal(raf.pending.size, 0);
  assert.equal(made.drawFrame, null);

  // Even if a stale callback fires manually after destroy, it must not draw
  callback(32);
  assert.equal(drawCalls, 0);
});

test('Escape cancels an active marker drag, releases pointer capture, cancels rAF, and prevents later commit', t => {
  const raf = mockRaf(t);
  const {made, reported} = editor();
  const captured = [], released = [];
  made.canvas.setPointerCapture = id => captured.push(id);
  made.canvas.releasePointerCapture = id => released.push(id);

  made.select({kind: 'camera'});
  made.pointerDown(press(40, 50));
  assert.deepEqual(captured, [1]);
  assert.deepEqual(made.selected, {kind: 'marker', index: 0});

  made.pointerMove(press(120, 80));
  assert.equal(raf.pending.size, 1);
  const [scheduledId] = raf.pending.keys();
  assert.ok(Math.abs(made.layout.markers[0].x - 0.6) < 1e-9);

  const esc = keyEvent('Escape');
  made.keyDown(esc);
  assert.equal(esc.prevented, true);
  assert.equal(esc.stopped, true);
  assert.deepEqual(released, [1]);
  assert.deepEqual(raf.cancelled, [scheduledId]);
  assert.equal(raf.pending.size, 0);
  assert.equal(made.drag, null);
  assert.equal(made.moved, false);
  assert.deepEqual([made.layout.markers[0].x, made.layout.markers[0].y], [0.2, 0.5]);
  assert.deepEqual(made.selected, {kind: 'camera'});
  assert.equal(reported.length, 0);

  // Subsequent move and up must not mutate or commit the canceled drag
  made.pointerMove(press(160, 80));
  made.pointerUp(press(160, 80));
  assert.deepEqual([made.layout.markers[0].x, made.layout.markers[0].y], [0.2, 0.5]);
  assert.equal(reported.length, 0);
});

test('pointercancel and Escape roll back moved markers, newly added markers, and placed cameras without calling onLayout', () => {
  const {made, reported} = editor({markerId: () => 'm42'});
  const released = [];
  made.canvas.setPointerCapture = () => {};
  made.canvas.releasePointerCapture = id => released.push(id);

  // Move existing marker then cancel via canvas pointercancel listener
  made.pointerDown(press(40, 50));
  made.pointerMove(press(140, 20));
  made.canvas.dispatchEvent({type: 'pointercancel', ...press(140, 20)});
  assert.deepEqual(released, [1]);
  assert.equal(made.drag, null);
  assert.deepEqual([made.layout.markers[0].x, made.layout.markers[0].y], [0.2, 0.5]);
  assert.equal(reported.length, 0);

  // Add marker mode: pointercancel removes uncommitted marker
  made.mode = 'marker';
  made.pointerDown(press(150, 20));
  assert.equal(made.layout.markers.length, 2);
  made.pointerMove(press(160, 30));
  made.canvas.dispatchEvent({type: 'pointercancel', ...press(160, 30)});
  assert.equal(made.layout.markers.length, 1);
  assert.equal(made.layout.markers[0].id, 'm7');
  assert.equal(reported.length, 0);

  // Camera mode: Escape restores prior camera state without switching mode
  made.mode = 'camera';
  made.pointerDown(press(120, 60));
  made.pointerMove(press(160, 20));
  made.keyDown(keyEvent('Escape'));
  assert.equal(made.mode, 'camera');
  assert.deepEqual([made.layout.camera.x, made.layout.camera.y, made.layout.camera.tx, made.layout.camera.ty], [0.5, 0.9, 0.5, 0.4]);
  assert.equal(reported.length, 0);

  // Camera mode with no prior camera: pointercancel restores camera to null
  const empty = editor({layout: {width: 2000, height: 1000, markers: [], camera: null}});
  empty.made.mode = 'camera';
  empty.made.pointerDown(press(100, 50));
  assert.ok(empty.made.layout.camera);
  empty.made.canvas.dispatchEvent({type: 'pointercancel', ...press(100, 50)});
  assert.equal(empty.made.layout.camera, null);
  assert.equal(empty.reported.length, 0);
});

test('mismatched pointerId events are ignored during an active drag', () => {
  const {made, reported} = editor();
  const pressWith = (x, y, pointerId) => ({...press(x, y), pointerId});

  made.pointerDown(pressWith(40, 50, 1));
  made.pointerMove(pressWith(140, 50, 2));
  assert.equal(made.layout.markers[0].x, 0.2);

  made.canvas.dispatchEvent({type: 'pointercancel', ...pressWith(140, 50, 2)});
  assert.ok(made.drag);

  made.pointerUp(pressWith(140, 50, 2));
  assert.ok(made.drag);
  assert.equal(reported.length, 0);

  made.pointerMove(pressWith(100, 50, 1));
  made.pointerUp(pressWith(100, 50, 1));
  assert.equal(made.drag, null);
  assert.equal(reported.length, 1);
  assert.ok(Math.abs(reported[0].markers[0].x - 0.5) < 1e-9);
});

test('dragging camera or target preserves non-zero separation on exact and near-coincident coordinates', () => {
  const {made, reported} = editor();

  // Drag camera from (100, 90) directly onto target at (100, 40)
  made.pointerDown(press(100, 90));
  assert.equal(made.drag.kind, 'camera');
  made.pointerMove(press(100, 40));
  let cam = made.layout.camera;
  assert.ok(Math.hypot(cam.tx - cam.x, cam.ty - cam.y) >= 0.01, 'exact camera-on-target drag must stay separated');
  made.pointerUp(press(100, 40));

  // Reset camera and test near-coincident floating-point camera drag (within 1e-3 of target)
  made.setLayout(LAYOUT);
  made.pointerDown(press(100, 90));
  made.pointerMove(press(100.05, 40.02));
  cam = made.layout.camera;
  assert.ok(Math.hypot(cam.tx - cam.x, cam.ty - cam.y) >= 0.01, 'near-coincident camera drag must stay separated');
  made.pointerUp(press(100.05, 40.02));

  // Reset camera and drag aim target from (100, 40) onto camera at (100, 90) and near-coincident point
  made.setLayout(LAYOUT);
  made.pointerDown(press(100, 40));
  assert.equal(made.drag.kind, 'target');
  made.pointerMove(press(100, 90));
  cam = made.layout.camera;
  assert.ok(Math.hypot(cam.tx - cam.x, cam.ty - cam.y) >= 0.01, 'exact target-on-camera drag must stay separated');
  made.pointerMove(press(100.05, 90.02));
  cam = made.layout.camera;
  assert.ok(Math.hypot(cam.tx - cam.x, cam.ty - cam.y) >= 0.01, 'near-coincident target drag must stay separated');
  made.pointerUp(press(100.05, 90.02));
  assert.ok(reported.length >= 3);
});

test('destroy during an active drag clears drag state and releases pointer capture safely', () => {
  const {made} = editor();
  const released = [];
  made.canvas.setPointerCapture = () => {};
  made.canvas.releasePointerCapture = id => released.push(id);

  made.pointerDown(press(40, 50));
  made.pointerMove(press(90, 50));
  assert.ok(made.drag);

  made.destroy();
  assert.equal(made.drag, null);
  assert.equal(made.moved, false);
  assert.deepEqual(released, [1]);
});

test('secondary pointerDown is ignored during an active drag', () => {
  const {made, reported} = editor();
  const pressWith = (x, y, pointerId) => ({...press(x, y), pointerId});

  made.pointerDown(pressWith(40, 50, 1));
  assert.equal(made.drag.kind, 'marker');
  assert.equal(made.drag.pointerId, 1);
  assert.deepEqual(made.selected, {kind: 'marker', index: 0});

  // Secondary pointer pressing on the camera must not replace drag state or selection
  made.pointerDown(pressWith(100, 90, 2));
  assert.equal(made.drag.kind, 'marker');
  assert.equal(made.drag.pointerId, 1);
  assert.deepEqual(made.selected, {kind: 'marker', index: 0});

  made.pointerMove(pressWith(100, 50, 1));
  made.pointerUp(pressWith(100, 50, 1));
  assert.equal(made.drag, null);
  assert.equal(reported.length, 1);
  assert.ok(Math.abs(reported[0].markers[0].x - 0.5) < 1e-9);
});

test('lostpointercapture, window blur, and setLayout cancel active drags and preserve pointerUp commit safety', t => {
  const raf = mockRaf(t);
  const windowListeners = new Map();
  const prevAdd = window.addEventListener;
  const prevRemove = window.removeEventListener;
  window.addEventListener = (type, fn) => {
    if (!windowListeners.has(type)) windowListeners.set(type, new Set());
    windowListeners.get(type).add(fn);
  };
  window.removeEventListener = (type, fn) => {
    windowListeners.get(type)?.delete(fn);
  };
  t.after(() => {
    window.addEventListener = prevAdd;
    window.removeEventListener = prevRemove;
  });

  let cancelCallbacks = 0;
  const {made, reported} = editor({onDragCancel: () => { cancelCallbacks++; }});
  const released = [];
  made.canvas.setPointerCapture = () => {};
  made.canvas.releasePointerCapture = id => {
    released.push(id);
    // Simulate browser firing synchronous lostpointercapture on release
    made.canvas.dispatchEvent({type: 'lostpointercapture', pointerId: id, stopPropagation() {}});
  };

  // 1. pointerUp clears drag BEFORE releasePointerCapture so synchronous lostpointercapture does not roll back commit
  made.pointerDown(press(40, 50));
  made.pointerMove(press(100, 50));
  made.pointerUp(press(100, 50));
  assert.equal(made.drag, null);
  assert.equal(cancelCallbacks, 0);
  assert.equal(reported.length, 1);
  assert.ok(Math.abs(made.layout.markers[0].x - 0.5) < 1e-9);

  // Reset layout back to LAYOUT
  made.setLayout(LAYOUT, {force: true});
  const layoutBeforeCancel = made.layout;

  // 2. Unexpected lostpointercapture rolls back drag in place (preserving layout identity) and invokes onDragCancel
  made.pointerDown(press(40, 50));
  made.pointerMove(press(140, 20));
  made.canvas.dispatchEvent({type: 'lostpointercapture', pointerId: 1, stopPropagation() {}});
  assert.equal(made.drag, null);
  assert.equal(made.layout, layoutBeforeCancel, 'cancelDrag must restore layout in place to preserve WeakMap identity');
  assert.deepEqual([made.layout.markers[0].x, made.layout.markers[0].y], [0.2, 0.5]);
  assert.equal(cancelCallbacks, 1);
  assert.equal(reported.length, 1);

  // 3. window blur cancels an active drag
  made.pointerDown(press(40, 50));
  made.pointerMove(press(160, 70));
  assert.ok(made.drag);
  for (const fn of [...(windowListeners.get('blur') ?? [])]) fn();
  assert.equal(made.drag, null);
  assert.equal(made.layout, layoutBeforeCancel);
  assert.deepEqual([made.layout.markers[0].x, made.layout.markers[0].y], [0.2, 0.5]);
  assert.equal(cancelCallbacks, 2);
  assert.equal(reported.length, 1);

  // 4. setLayout(..., {force: true}) during active drag clears drag, releases capture, cancels rAF, and prevents stale cancel/move
  released.length = 0;
  made.pointerDown(press(40, 50));
  made.pointerMove(press(150, 80));
  assert.equal(raf.pending.size, 1);
  const newClipLayout = {width: 2000, height: 1000, markers: [{id: 'm9', x: 0.8, y: 0.2, label: 'OTHER'}], camera: null};
  made.setLayout(newClipLayout, {force: true});
  assert.equal(made.drag, null);
  assert.equal(made.moved, false);
  assert.equal(raf.pending.size, 0);
  assert.deepEqual(released, [1]);
  assert.equal(cancelCallbacks, 3);
  assert.equal(made.layout.markers[0].id, 'm9');

  // Subsequent pointercancel / Escape / pointerMove must not restore previous clip's beforeLayout or throw
  made.canvas.dispatchEvent({type: 'pointercancel', ...press(150, 80)});
  made.keyDown(keyEvent('Escape'));
  made.pointerMove(press(120, 60));
  assert.equal(made.layout.markers[0].id, 'm9');
  assert.deepEqual([made.layout.markers[0].x, made.layout.markers[0].y], [0.8, 0.2]);

  // 5. setLayout(sameLayout) without force during active drag still resets mutated in-memory coordinates
  made.setLayout(LAYOUT, {force: true});
  made.pointerDown(press(40, 50));
  made.pointerMove(press(140, 80));
  assert.ok(Math.abs(made.layout.markers[0].x - 0.7) < 1e-9);
  made.setLayout(LAYOUT);
  assert.equal(made.drag, null);
  assert.deepEqual([made.layout.markers[0].x, made.layout.markers[0].y], [0.2, 0.5]);

  // 6. destroy() unregisters the window blur listener
  assert.equal(windowListeners.get('blur')?.size, 1);
  made.destroy();
  assert.equal(windowListeners.get('blur')?.size, 0);
});

test('non-Escape keys are ignored and prevented during an active drag and missing markers do not throw in pointerMove', () => {
  const {made, reported} = editor();

  made.pointerDown(press(40, 50));
  made.pointerMove(press(100, 50));
  assert.ok(made.drag);

  for (const key of ['Delete', 'Backspace', 'ArrowRight', 'Enter', ' ', 'Tab', '[', ']']) {
    const ev = keyEvent(key);
    made.keyDown(ev);
    assert.equal(ev.prevented, true, `${key} should be prevented during active drag`);
    assert.equal(ev.stopped, true, `${key} should stop propagation during active drag`);
  }

  // Marker still exists, drag still active, nothing committed
  assert.equal(made.layout.markers.length, 1);
  assert.ok(made.drag);
  assert.equal(reported.length, 0);

  // Defensive check: if markers array were mutated externally mid-drag, pointerMove must not throw
  made.layout.markers.length = 0;
  assert.doesNotThrow(() => made.pointerMove(press(120, 60)));

  // Escape still cancels and restores the pre-drag marker
  const esc = keyEvent('Escape');
  made.keyDown(esc);
  assert.equal(made.drag, null);
  assert.equal(made.layout.markers.length, 1);
  assert.deepEqual([made.layout.markers[0].x, made.layout.markers[0].y], [0.2, 0.5]);
  assert.equal(reported.length, 0);
});

