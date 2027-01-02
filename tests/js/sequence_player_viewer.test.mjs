import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom, findAll} from '../web/fake_dom.mjs';

installDom();

// Track ResizeObserver instances for resize + destroy() assertions.
const activeObservers = [];
class FakeResizeObserver {
  constructor(callback) {
    this.callback = callback;
    this.observed = new Set();
    this.disconnected = false;
    activeObservers.push(this);
  }
  observe(el) {
    this.observed.add(el);
  }
  unobserve(el) {
    this.observed.delete(el);
  }
  disconnect() {
    this.disconnected = true;
    this.observed.clear();
  }
  trigger() {
    if (!this.disconnected) this.callback([]);
  }
}
globalThis.ResizeObserver = FakeResizeObserver;

// Enhance FakeElement with media element stubs, querySelector, and pointer capture tracking.
const baseCreateElement = document.createElement;
function enhanceNode(node, tag) {
  node.matches = (selector) => {
    if (selector === 'video') return node.tagName === 'VIDEO';
    if (selector === 'audio') return node.tagName === 'AUDIO';
    if (selector.startsWith('.')) return node.classList.contains(selector.slice(1));
    return node.tagName === selector.toUpperCase();
  };
  node.querySelectorAll = (selector) => findAll(node, (n) => n !== node && n.matches?.(selector));
  node.querySelector = (selector) => node.querySelectorAll(selector)[0] ?? null;
  node.capturedPointers = [];
  node.releasedPointers = [];
  node.setPointerCapture = (id) => { node.capturedPointers.push(id); };
  node.releasePointerCapture = (id) => { node.releasedPointers.push(id); };

  if (tag === 'video' || tag === 'audio') {
    node.paused = true;
    node.ended = false;
    node.muted = false;
    node.volume = 1;
    node.playbackRate = 1;
    node.currentTime = 0;
    node.readyState = 2;
    node.videoWidth = 0;
    node.videoHeight = 0;
    node.playCalls = 0;
    node.pauseCalls = 0;
    Object.defineProperty(node, 'src', {
      configurable: true,
      get() { return this.getAttribute('src') ?? ''; },
      set(val) { this.setAttribute('src', val); },
    });
    node.play = () => {
      node.paused = false;
      node.ended = false;
      node.playCalls += 1;
      return Promise.resolve();
    };
    node.pause = () => {
      node.paused = true;
      node.pauseCalls += 1;
    };
    node.load = () => {};
  }
  return node;
}
document.createElement = (tag) => enhanceNode(baseCreateElement(tag), tag);

const docListeners = new Map();
document.addEventListener = (type, fn) => {
  if (!docListeners.has(type)) docListeners.set(type, []);
  docListeners.get(type).push(fn);
};
document.removeEventListener = (type, fn) => {
  docListeners.set(type, (docListeners.get(type) ?? []).filter((f) => f !== fn));
};
document.dispatchEvent = (event) => {
  for (const fn of [...(docListeners.get(event.type) ?? [])]) fn(event);
  return true;
};

const winListeners = new Map();
globalThis.window = {
  addEventListener(type, fn) {
    if (!winListeners.has(type)) winListeners.set(type, []);
    winListeners.get(type).push(fn);
  },
  removeEventListener(type, fn) {
    winListeners.set(type, (winListeners.get(type) ?? []).filter((f) => f !== fn));
  },
  dispatchEvent(event) {
    for (const fn of [...(winListeners.get(event.type) ?? [])]) fn(event);
    return true;
  },
};

const {
  SequencePlayer,
  VIEWER_ZOOM_MIN,
  VIEWER_ZOOM_MAX,
  VIEWER_ZOOM_PRESETS,
  normalizeViewerZoom,
  normalizeViewerGuide,
  computeViewerContentRect,
  clampViewerPan,
} = await import('../../web/h3c_sequence_player.mjs');

function makePlaylist(segments = null) {
  const segs = segments ?? [
    {
      kind: 'clip',
      boxId: 'c1',
      label: 'Clip 1',
      url: '/view/clip1.mp4',
      sourceStartSec: 0,
      sourceEndSec: 2,
      outputStartSec: 0,
      outputEndSec: 2,
      speed: 1,
      reverse: false,
      audioPitchPreserve: true,
    },
  ];
  return {
    mode: 'full',
    segments: segs,
    audioTracks: [],
    cutTransitions: [],
    replacesClipAudio: false,
    totalDuration: segs.length ? segs[segs.length - 1].outputEndSec : 0,
    totalFrames: segs.length ? Math.round(segs[segs.length - 1].outputEndSec * 24) : 0,
    renderedBoxes: segs.length,
    totalBoxes: segs.length,
    hasOverlapApprox: false,
    hasPendingBridge: false,
    clock: [],
    key: `full|${segs.map((s) => s.url).join(',')}`,
  };
}

function mockStageSize(player, width, height) {
  player._stage.getBoundingClientRect = () => ({
    left: 0,
    top: 0,
    width,
    height,
    right: width,
    bottom: height,
  });
}

function approx(actual, expected, eps = 1e-3) {
  assert.ok(Math.abs(actual - expected) <= eps, `expected ${actual} ≈ ${expected} (eps=${eps})`);
}

// ============================================================================
// Pure helper math
// ============================================================================

test('normalizeViewerZoom and normalizeViewerGuide clamp and fall back safely', () => {
  assert.equal(normalizeViewerZoom('fit'), 'fit');
  assert.equal(normalizeViewerZoom(undefined), 'fit');
  assert.equal(normalizeViewerZoom('invalid'), 'fit');
  assert.equal(normalizeViewerZoom(0), 'fit');
  assert.equal(normalizeViewerZoom(-2), 'fit');
  assert.equal(normalizeViewerZoom(0.1), VIEWER_ZOOM_MIN);
  assert.equal(normalizeViewerZoom(0.5), 0.5);
  assert.equal(normalizeViewerZoom('1'), 'fit');
  assert.equal(normalizeViewerZoom(1), 'fit');
  assert.equal(normalizeViewerZoom(1.5), 1.5);
  assert.equal(normalizeViewerZoom(2), 2);
  assert.equal(normalizeViewerZoom(4), 4);
  assert.equal(normalizeViewerZoom(99), VIEWER_ZOOM_MAX);
  assert.deepEqual([...VIEWER_ZOOM_PRESETS], ['fit', 0.5, 1.5, 2, 4]);

  assert.equal(normalizeViewerGuide('off'), 'off');
  assert.equal(normalizeViewerGuide('thirds'), 'thirds');
  assert.equal(normalizeViewerGuide('SAFE'), 'safe');
  assert.equal(normalizeViewerGuide('crosshair'), 'crosshair');
  assert.equal(normalizeViewerGuide('bogus'), 'off');
  assert.equal(normalizeViewerGuide(null), 'off');
});

test('computeViewerContentRect handles letterboxed, pillarboxed, exact, and unloaded video dimensions', () => {
  // Exact 16:9 inside 800x450
  const exact = computeViewerContentRect(800, 450, 1280, 720);
  approx(exact.left, 0);
  approx(exact.top, 0);
  approx(exact.width, 800);
  approx(exact.height, 450);

  // Letterboxed ultrawide (2560x1080) inside 800x450
  const letter = computeViewerContentRect(800, 450, 2560, 1080);
  approx(letter.left, 0);
  approx(letter.width, 800);
  approx(letter.height, 800 / (2560 / 1080));
  approx(letter.top, (450 - letter.height) / 2);

  // Pillarboxed vertical (720x1280) inside 800x450
  const pillar = computeViewerContentRect(800, 450, 720, 1280);
  approx(pillar.top, 0);
  approx(pillar.height, 450);
  approx(pillar.width, 450 * (720 / 1280));
  approx(pillar.left, (800 - pillar.width) / 2);

  // Unloaded metadata (videoWidth === 0) falls back to full stage bounds
  const fallback = computeViewerContentRect(800, 450, 0, 0);
  assert.deepEqual(fallback, {left: 0, top: 0, width: 800, height: 450});
});

test('clampViewerPan keeps zoomed content within stage bounds for landscape and pillarboxed videos', () => {
  // At or below 1x -> always (0, 0)
  assert.deepEqual(clampViewerPan(100, -50, 1, 800, 450), {x: 0, y: 0});
  assert.deepEqual(clampViewerPan(100, -50, 0.5, 800, 450), {x: 0, y: 0});

  // 2x on 800x450 full-frame -> maxX = 400, maxY = 225
  assert.deepEqual(clampViewerPan(900, -900, 2, 800, 450), {x: 400, y: -225});

  // 2x on pillarboxed 9:16 video (content 253.125x450 inside 800x450):
  // horizontal content*2 = 506.25 <= 800 -> maxX = 0; vertical content*2 = 900 -> maxY = 225
  const pillarRect = computeViewerContentRect(800, 450, 720, 1280);
  assert.deepEqual(clampViewerPan(200, 500, 2, 800, 450, pillarRect), {x: 0, y: 225});
});

// ============================================================================
// SequencePlayer zoom, wheel, pan, click-vs-drag, dblclick, guides, cleanup
// ============================================================================

test('SequencePlayer wraps slots/gap/guides in .h3csp-viewport and supports zoom presets + wheel clamping', () => {
  const prefEvents = [];
  const player = new SequencePlayer(makePlaylist(), {
    width: 1280,
    height: 720,
    onViewerPrefsChange: (prefs) => prefEvents.push(prefs),
  });
  mockStageSize(player, 800, 450);

  // DOM structure: _stage > _viewport > [_slots[0], _slots[1], _gapOverlay, _guidesSvg]
  assert.ok(player._viewport.classList.contains('h3csp-viewport'));
  assert.ok(player._viewport.parentNode === player._stage);
  assert.ok(player._slots[0].parentNode === player._viewport);
  assert.ok(player._slots[1].parentNode === player._viewport);
  assert.ok(player._gapOverlay.parentNode === player._viewport);
  assert.ok(player._guidesSvg.parentNode === player._viewport);
  assert.equal(player._guidesSvg.getAttribute('aria-hidden'), 'true');

  // Preset selection via select element (Fit (100%) collapses 1x, plus 50%, 150%, 200%, 400%)
  const presetValues = player._zoomSelect.children.filter((o) => o.value !== 'custom').map((o) => o.value);
  assert.deepEqual(presetValues, ['fit', '0.5', '1.5', '2', '4']);
  assert.equal(player._zoomSelect.children[0].textContent, 'Fit (100%)');

  player._zoomSelect.value = '2';
  player._zoomSelect.fire('change');
  assert.equal(player.viewerZoom, 2);
  assert.equal(player._viewport.style.transform, 'translate(0px, 0px) scale(2)');
  assert.equal(player._stage.classList.contains('is-pannable'), true);
  assert.deepEqual(prefEvents.at(-1), {viewerZoom: 2, viewerGuide: 'off'});

  // Preset 150% and 400%
  player._zoomSelect.value = '1.5';
  player._zoomSelect.fire('change');
  assert.equal(player.viewerZoom, 1.5);
  player._zoomSelect.value = '4';
  player._zoomSelect.fire('change');
  assert.equal(player.viewerZoom, 4);

  // Preset 50%
  player._zoomSelect.value = '0.5';
  player._zoomSelect.fire('change');
  assert.equal(player.viewerZoom, 0.5);
  assert.equal(player._stage.classList.contains('is-pannable'), false);

  // Wheel deltaMode normalization (Firefox DOM_DELTA_LINE=1 and DOM_DELTA_PAGE=2)
  player.setViewerZoom('fit');
  player._stage.dispatchEvent({type: 'wheel', deltaY: -3, deltaMode: 0, preventDefault() {}});
  const pixelZoom = player.viewerZoom;
  player.setViewerZoom('fit');
  player._stage.dispatchEvent({type: 'wheel', deltaY: -3, deltaMode: 1, preventDefault() {}});
  const lineZoom = player.viewerZoom;
  assert.ok(lineZoom > pixelZoom, `expected line-mode zoom (${lineZoom}) > pixel-mode zoom (${pixelZoom})`);
  player.setViewerZoom('fit');
  player._stage.dispatchEvent({type: 'wheel', deltaY: -1, deltaMode: 2, preventDefault() {}});
  assert.ok(player.viewerZoom > lineZoom, 'expected page-mode zoom > line-mode zoom');

  // Wheel zoom in repeatedly -> clamps at VIEWER_ZOOM_MAX (4)
  for (let i = 0; i < 20; i++) {
    player._stage.dispatchEvent({type: 'wheel', deltaY: -200, preventDefault() {}});
  }
  assert.equal(player.viewerZoom, VIEWER_ZOOM_MAX);

  // Wheel zoom out repeatedly -> clamps at VIEWER_ZOOM_MIN (0.5)
  for (let i = 0; i < 30; i++) {
    player._stage.dispatchEvent({type: 'wheel', deltaY: 200, preventDefault() {}});
  }
  assert.equal(player.viewerZoom, VIEWER_ZOOM_MIN);

  // Non-preset wheel zoom displays custom percentage in _zoomSelect
  player.setViewerZoom(1.35);
  assert.equal(player._zoomSelect.value, 'custom');
  assert.equal(player._zoomCustomOption.hidden, false);
  assert.equal(player._zoomCustomOption.textContent, '135%');

  player.destroy();
});

test('SequencePlayer drag-to-pan clamps offsets, suppresses stage click toggle, and resets on dblclick', () => {
  const player = new SequencePlayer(makePlaylist(), {width: 1280, height: 720});
  mockStageSize(player, 800, 450);
  player._activeSlot().videoWidth = 1280;
  player._activeSlot().videoHeight = 720;
  player.setViewerZoom(2);

  // Dragging 150px right, 100px down -> pans and suppresses subsequent click
  assert.equal(player.paused, true);
  player._stage.dispatchEvent({type: 'pointerdown', button: 0, pointerId: 1, clientX: 200, clientY: 200});
  assert.equal(player._stage.classList.contains('is-panning'), true);
  player._stage.dispatchEvent({type: 'pointermove', pointerId: 1, clientX: 350, clientY: 300, preventDefault() {}});
  assert.equal(player.panX, 150);
  assert.equal(player.panY, 100);

  // Drag far beyond bounds -> clamped to (400, 225)
  player._stage.dispatchEvent({type: 'pointermove', pointerId: 1, clientX: 1200, clientY: 1200, preventDefault() {}});
  assert.equal(player.panX, 400);
  assert.equal(player.panY, 225);

  player._stage.dispatchEvent({type: 'pointerup', pointerId: 1});
  assert.equal(player._stage.classList.contains('is-panning'), false);

  // Click immediately after drag must NOT toggle playback
  player._stage.click();
  assert.equal(player.paused, true);

  // Next plain click DOES toggle playback
  player._stage.click();
  assert.equal(player.paused, false);
  player._stage.click();
  assert.equal(player.paused, true);

  // Double-click resets zoom to 'fit' and pan to (0, 0)
  player._stage.dispatchEvent({type: 'dblclick', preventDefault() {}});
  assert.equal(player.viewerZoom, 'fit');
  assert.equal(player.panX, 0);
  assert.equal(player.panY, 0);
  assert.equal(player._viewport.style.transform, '');

  player.destroy();
});

test('SequencePlayer pan drag handles pointercancel, off-stage pointerup auto-expiry, re-entrancy, and release() teardown', async () => {
  const player = new SequencePlayer(makePlaylist(), {width: 1280, height: 720});
  mockStageSize(player, 800, 450);
  player._activeSlot().videoWidth = 1280;
  player._activeSlot().videoHeight = 720;
  player.setViewerZoom(2);

  // Re-entrancy guard: second pointerdown while already dragging is ignored
  player._stage.dispatchEvent({type: 'pointerdown', button: 0, pointerId: 10, clientX: 100, clientY: 100});
  player._stage.dispatchEvent({type: 'pointerdown', button: 0, pointerId: 11, clientX: 200, clientY: 200});
  assert.deepEqual(player._stage.capturedPointers, [10]);

  // pointercancel after movement must NOT suppress the next click
  player._stage.dispatchEvent({type: 'pointermove', pointerId: 10, clientX: 150, clientY: 120, preventDefault() {}});
  player._stage.dispatchEvent({type: 'pointercancel', pointerId: 10});
  assert.deepEqual(player._stage.releasedPointers, [10]);
  assert.equal(player.paused, true);
  player._stage.click();
  assert.equal(player.paused, false);
  player.pause();

  // Off-stage pointerup with no click auto-expires on next tick so future click is not swallowed
  player._stage.dispatchEvent({type: 'pointerdown', button: 0, pointerId: 12, clientX: 100, clientY: 100});
  player._stage.dispatchEvent({type: 'pointermove', pointerId: 12, clientX: 160, clientY: 130, preventDefault() {}});
  player._stage.dispatchEvent({type: 'pointerup', pointerId: 12});
  await new Promise((resolve) => setTimeout(resolve, 0));
  player._stage.click();
  assert.equal(player.paused, false);
  player.pause();

  // release() during an active pan drag cancels drag and releases pointer capture
  player._stage.dispatchEvent({type: 'pointerdown', button: 0, pointerId: 13, clientX: 100, clientY: 100});
  assert.equal(player._stage.classList.contains('is-panning'), true);
  player.release();
  assert.equal(player._stage.classList.contains('is-panning'), false);
  assert.equal(player._panDragging, false);
  assert.ok(player._stage.releasedPointers.includes(13));

  player.destroy();
});

test('SequencePlayer re-clamps pan on stage resize and aspect-ratio change via loadedmetadata', () => {
  activeObservers.length = 0;
  const player = new SequencePlayer(makePlaylist(), {width: 1280, height: 720});
  mockStageSize(player, 800, 450);
  player._activeSlot().videoWidth = 1280;
  player._activeSlot().videoHeight = 720;
  player.setViewerZoom(2);

  // Pan to right edge (400, 225)
  player._stage.dispatchEvent({type: 'pointerdown', button: 0, pointerId: 2, clientX: 0, clientY: 0});
  player._stage.dispatchEvent({type: 'pointermove', pointerId: 2, clientX: 500, clientY: 500, preventDefault() {}});
  player._stage.dispatchEvent({type: 'pointerup', pointerId: 2});
  assert.equal(player.panX, 400);
  assert.equal(player.panY, 225);

  // Shrink stage to 400x225 and trigger ResizeObserver -> max pan shrinks to (200, 112.5)
  mockStageSize(player, 400, 225);
  assert.ok(activeObservers.length > 0);
  activeObservers.at(-1).trigger();
  approx(player.panX, 200);
  approx(player.panY, 112.5);

  // Switch active clip metadata to 9:16 portrait -> horizontal pan re-clamps to 0
  player._activeSlot().videoWidth = 720;
  player._activeSlot().videoHeight = 1280;
  player._activeSlot().dispatchEvent({type: 'loadedmetadata'});
  approx(player.panX, 0);
  approx(player.panY, 112.5);

  player.destroy();
});

test('SequencePlayer SVG framing guides align to letterboxed/pillarboxed video rects and fallback when unloaded', () => {
  const player = new SequencePlayer(makePlaylist(), {width: 1280, height: 720});
  mockStageSize(player, 800, 450);

  // Off by default (uses hidden attribute for SVGElement compatibility in real browsers)
  assert.equal(player._guidesSvg.getAttribute('hidden'), '');
  assert.equal(player._guidesSvg.children.length, 0);

  // Rule of thirds before metadata loads (videoWidth=0 -> stage bounds 800x450)
  player._guideSelect.value = 'thirds';
  player._guideSelect.fire('change');
  assert.equal(player.viewerGuide, 'thirds');
  assert.equal(player._guidesSvg.getAttribute('hidden'), null);
  assert.equal(player._guidesSvg.getAttribute('viewBox'), '0 0 800 450');
  assert.equal(player._guidesSvg.children.length, 4);
  approx(Number(player._guidesSvg.children[0].getAttribute('x1')), 800 / 3);
  approx(Number(player._guidesSvg.children[2].getAttribute('y1')), 450 / 3);

  // Letterboxed ultrawide (2560x1080) -> loadedmetadata updates guide rect
  player._activeSlot().videoWidth = 2560;
  player._activeSlot().videoHeight = 1080;
  player._activeSlot().dispatchEvent({type: 'loadedmetadata'});
  const letterRect = player.getGuideRect();
  approx(letterRect.left, 0);
  approx(letterRect.width, 800);
  approx(letterRect.height, 337.5);
  approx(letterRect.top, 56.25);

  // Safe 90% / 80% rects inside letterboxed rect
  player.setViewerGuide('safe');
  assert.equal(player._guidesSvg.children.length, 2);
  const [actionSafe, titleSafe] = player._guidesSvg.children;
  approx(Number(actionSafe.getAttribute('x')), letterRect.left + letterRect.width * 0.05);
  approx(Number(actionSafe.getAttribute('y')), letterRect.top + letterRect.height * 0.05);
  approx(Number(actionSafe.getAttribute('width')), letterRect.width * 0.9);
  approx(Number(actionSafe.getAttribute('height')), letterRect.height * 0.9);
  approx(Number(titleSafe.getAttribute('x')), letterRect.left + letterRect.width * 0.1);
  approx(Number(titleSafe.getAttribute('y')), letterRect.top + letterRect.height * 0.1);
  approx(Number(titleSafe.getAttribute('width')), letterRect.width * 0.8);
  approx(Number(titleSafe.getAttribute('height')), letterRect.height * 0.8);

  // Pillarboxed portrait (720x1280) + Crosshair
  player._activeSlot().videoWidth = 720;
  player._activeSlot().videoHeight = 1280;
  player._activeSlot().dispatchEvent({type: 'loadedmetadata'});
  player.setViewerGuide('crosshair');
  const pillarRect = player.getGuideRect();
  approx(pillarRect.top, 0);
  approx(pillarRect.height, 450);
  approx(pillarRect.width, 253.125);
  assert.equal(player._guidesSvg.children.length, 3);
  const [vLine, hLine, circle] = player._guidesSvg.children;
  approx(Number(vLine.getAttribute('x1')), 400);
  approx(Number(hLine.getAttribute('y1')), 225);
  approx(Number(circle.getAttribute('cx')), 400);
  approx(Number(circle.getAttribute('cy')), 225);

  // Fullscreen change re-syncs layout
  mockStageSize(player, 1600, 900);
  document.dispatchEvent({type: 'fullscreenchange'});
  assert.equal(player._guidesSvg.getAttribute('viewBox'), '0 0 1600 900');

  // Switching back to 'off' sets hidden attribute again
  player.setViewerGuide('off');
  assert.equal(player._guidesSvg.getAttribute('hidden'), '');
  assert.equal(player._guidesSvg.children.length, 0);

  player.destroy();
});

test('SequencePlayer respects isViewerInteractionBlocked overlay guard and cleans up in destroy()', () => {
  activeObservers.length = 0;
  let blocked = false;
  const prefEvents = [];
  const player = new SequencePlayer(makePlaylist(), {
    width: 1280,
    height: 720,
    viewerZoom: 2,
    viewerGuide: 'thirds',
    isViewerInteractionBlocked: () => blocked,
    onViewerPrefsChange: (prefs) => prefEvents.push(prefs),
  });
  mockStageSize(player, 800, 450);

  // Activate overlay guard: wheel, drag pan, dblclick, and stage click are ignored
  blocked = true;
  player._stage.dispatchEvent({type: 'wheel', deltaY: -200, preventDefault() {}});
  assert.equal(player.viewerZoom, 2);

  player._stage.dispatchEvent({type: 'pointerdown', button: 0, pointerId: 3, clientX: 0, clientY: 0});
  player._stage.dispatchEvent({type: 'pointermove', pointerId: 3, clientX: 100, clientY: 100, preventDefault() {}});
  player._stage.dispatchEvent({type: 'pointerup', pointerId: 3});
  assert.equal(player.panX, 0);
  assert.equal(player.panY, 0);

  player._stage.dispatchEvent({type: 'dblclick', preventDefault() {}});
  assert.equal(player.viewerZoom, 2);

  // Resetting for overlay open resets to fit without overwriting persisted prefs when emit: false
  player.resetViewerZoom({emit: false});
  assert.equal(player.viewerZoom, 'fit');
  assert.equal(prefEvents.length, 0);

  // While blocked, _zoomSelect and non-'fit' setViewerZoom are ignored and select snaps back to 'fit'
  player._zoomSelect.value = '2';
  player._zoomSelect.fire('change');
  assert.equal(player.viewerZoom, 'fit');
  assert.equal(player._zoomSelect.value, 'fit');
  player.setViewerZoom(2);
  assert.equal(player.viewerZoom, 'fit');

  // Fresh mount while blocked starts at 'fit' regardless of persisted viewerZoom
  const blockedMount = new SequencePlayer(makePlaylist(), {
    width: 1280,
    height: 720,
    viewerZoom: 2,
    isViewerInteractionBlocked: () => true,
  });
  assert.equal(blockedMount.viewerZoom, 'fit');
  blockedMount.destroy();

  const obs = activeObservers.at(-2);
  assert.equal(obs.disconnected, false);
  const winMoveCountBefore = (winListeners.get('pointermove') ?? []).length;
  assert.ok(winMoveCountBefore >= 1);

  player.destroy();
  assert.equal(obs.disconnected, true);
  assert.equal((winListeners.get('pointermove') ?? []).length, winMoveCountBefore - 1);
  assert.equal(player._slotListeners.length, 0);
});

test('Studio hides passive stageMaskPreview when SequencePlayer is zoomed or panned', async () => {
  const {Studio} = await import('../../web/h3c_studio.mjs');
  const transformEvents = [];
  const player = new SequencePlayer(makePlaylist(), {
    width: 1280,
    height: 720,
    onViewerTransformChange: (ev) => transformEvents.push(ev),
  });
  mockStageSize(player, 800, 450);

  const studioStub = {
    root: {hidden: false},
    host: {editor: {}},
    patchInspector: {_maskOpen: false},
    inspectorTarget: {kind: 'patch', boxId: 'c1', patchId: 'p1'},
    moving: false,
    view: 'full',
    isTimelineExpanded: () => false,
    _isCompareMounted: () => false,
    _isSequenceMounted: () => true,
    screen: {querySelector: () => null},
    sequencePlayer: player,
  };

  // At Fit (100%) with (0, 0) pan, passive stageMaskPreview is allowed
  assert.equal(Studio.prototype._canShowStageMaskPreview.call(studioStub), true);

  // Zooming to 200% fires onViewerTransformChange and hides passive stageMaskPreview
  player.setViewerZoom(2);
  assert.equal(transformEvents.at(-1)?.isZoomedOrPanned, true);
  assert.equal(Studio.prototype._canShowStageMaskPreview.call(studioStub), false);

  // Resetting to Fit (100%) re-enables passive stageMaskPreview
  player.resetViewerZoom();
  assert.equal(transformEvents.at(-1)?.isZoomedOrPanned, false);
  assert.equal(Studio.prototype._canShowStageMaskPreview.call(studioStub), true);

  player.destroy();
});

test('Studio loadLayout/saveLayout persists viewerZoom and viewerGuide and handles invalid storage safely', async () => {
  const store = new Map();
  const prevStorage = globalThis.localStorage;
  globalThis.localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => { store.set(k, String(v)); },
  };
  try {
    const {Studio} = await import('../../web/h3c_studio.mjs');
    const stub = {
      layout: null,
      _saveLayoutTimer: null,
    };

    // Empty storage -> defaults to fit / off
    const defaults = Studio.prototype.loadLayout.call(stub);
    assert.equal(defaults.viewerZoom, 'fit');
    assert.equal(defaults.viewerGuide, 'off');

    // Persist valid values
    stub.layout = {...defaults, viewerZoom: 2, viewerGuide: 'safe'};
    Studio.prototype.saveLayout.call(stub);
    const reloaded = Studio.prototype.loadLayout.call(stub);
    assert.equal(reloaded.viewerZoom, 2);
    assert.equal(reloaded.viewerGuide, 'safe');

    // Invalid values in localStorage -> safe fallback
    for (const key of store.keys()) {
      store.set(key, JSON.stringify({viewerZoom: 'not-a-zoom', viewerGuide: 'unknown'}));
    }
    const sanitized = Studio.prototype.loadLayout.call(stub);
    assert.equal(sanitized.viewerZoom, 'fit');
    assert.equal(sanitized.viewerGuide, 'off');

    // Unavailable / throwing localStorage -> safe fallback
    globalThis.localStorage = {
      getItem() { throw new Error('SecurityError'); },
      setItem() { throw new Error('QuotaExceededError'); },
    };
    const safeFallback = Studio.prototype.loadLayout.call(stub);
    assert.equal(safeFallback.viewerZoom, 'fit');
    assert.equal(safeFallback.viewerGuide, 'off');
    assert.doesNotThrow(() => Studio.prototype.saveLayout.call(stub));
  } finally {
    globalThis.localStorage = prevStorage;
  }
});

function createMockScrubWebAudio({ state = 'running', decodeReject = false, bufferDuration = 4, keepSuspended = false, supportCancelAndHold = true } = {}) {
  const createdContexts = [];
  class MockAudioParam {
    constructor(initial = 1) {
      this._defaultValue = initial;
      this.value = initial;
      this.curves = [];
      this._activeCurves = [];
      this.events = [];
      if (supportCancelAndHold) {
        this.cancelAndHoldAtTime = (cancelTime) => {
          this.events.push({ type: 'cancelAndHold', time: cancelTime });
          const remaining = [];
          for (const c of this._activeCurves) {
            if (c.startTime >= cancelTime) continue;
            if (c.startTime < cancelTime && cancelTime < c.startTime + c.duration) {
              const frac = (cancelTime - c.startTime) / c.duration;
              const idx = Math.min(c.values.length - 1, Math.max(0, Math.round(frac * (c.values.length - 1))));
              this.value = c.values[idx];
              // Truncated curve ends at cancelTime; strictly future events (> cancelTime) no longer overlap it.
              remaining.push({ ...c, duration: Math.max(0, cancelTime - c.startTime) });
            } else {
              remaining.push(c);
            }
          }
          this._activeCurves = remaining;
        };
      }
    }
    _assertNoActiveCurveOverlap(time) {
      for (const c of this._activeCurves) {
        if (time >= c.startTime && time <= c.startTime + c.duration) {
          const err = new Error(`Cannot schedule automation at ${time} overlapping active setValueCurveAtTime [${c.startTime}, ${c.startTime + c.duration}]`);
          err.name = 'NotSupportedError';
          throw err;
        }
      }
    }
    setValueAtTime(value, time) {
      this._assertNoActiveCurveOverlap(time);
      this.value = value;
      this.events.push({ type: 'set', value, time });
    }
    linearRampToValueAtTime(value, time) {
      this._assertNoActiveCurveOverlap(time);
      this.events.push({ type: 'ramp', value, time });
    }
    cancelScheduledValues(cancelTime) {
      this.events.push({ type: 'cancel', time: cancelTime });
      const prevCount = this._activeCurves.length;
      // Per Web Audio API §1.10.2, cancelScheduledValues only cancels events with startTime >= cancelTime.
      this._activeCurves = this._activeCurves.filter((c) => c.startTime < cancelTime);
      if (cancelTime === 0 && prevCount > 0 && this._activeCurves.length === 0) {
        this.value = this._defaultValue;
      }
    }
    setValueCurveAtTime(values, startTime, duration) {
      const entry = { values: Array.from(values), startTime, duration };
      this.curves.push(entry);
      this._activeCurves.push(entry);
    }
  }
  class MockGainNode {
    constructor() {
      this.gain = new MockAudioParam(1);
      this.connections = [];
      this.disconnected = false;
    }
    connect(dest) {
      this.connections.push(dest);
      return dest;
    }
    disconnect() {
      this.disconnected = true;
    }
  }
  class MockBufferSourceNode {
    constructor() {
      this.buffer = null;
      this.connections = [];
      this.started = [];
      this.stopped = 0;
      this.disconnected = false;
      this.onended = null;
    }
    connect(dest) {
      this.connections.push(dest);
      return dest;
    }
    disconnect() {
      this.disconnected = true;
    }
    start(when = 0, offset = 0, duration = undefined) {
      this.started.push({ when, offset, duration });
    }
    stop(when = undefined) {
      this.stopped += 1;
      this.stopWhen = when;
    }
  }
  class MockAudioContext {
    constructor() {
      this.state = state;
      this.currentTime = 1.25;
      this.destination = { kind: 'destination' };
      this.resumeCalls = 0;
      this.closeCalls = 0;
      this.bufferSources = [];
      this.gainNodes = [];
      this.decodeCalls = 0;
      createdContexts.push(this);
    }
    resume() {
      this.resumeCalls += 1;
      if (!keepSuspended) this.state = 'running';
      return Promise.resolve();
    }
    close() {
      this.closeCalls += 1;
      this.state = 'closed';
      return Promise.resolve();
    }
    createGain() {
      const node = new MockGainNode();
      this.gainNodes.push(node);
      return node;
    }
    createChannelSplitter() {
      return { connect() {}, disconnect() {} };
    }
    createAnalyser() {
      return { fftSize: 1024, smoothingTimeConstant: 0, connect() {}, disconnect() {}, getFloatTimeDomainData() {} };
    }
    createMediaElementSource() {
      return { connect() {}, disconnect() {} };
    }
    createBufferSource() {
      const src = new MockBufferSourceNode();
      this.bufferSources.push(src);
      return src;
    }
    decodeAudioData() {
      this.decodeCalls += 1;
      if (decodeReject) return Promise.reject(new Error('decode failed'));
      return Promise.resolve({ duration: bufferDuration, sampleRate: 48000, numberOfChannels: 2 });
    }
  }
  return { MockAudioContext, createdContexts };
}

test('SequencePlayer Web Audio scrubbing: Hann-windowed 60ms grain, mixBus routing, mute/disabled/solo gating, and suspended context resume', async () => {
  const prevAudioCtx = globalThis.AudioContext;
  const prevFetch = globalThis.fetch;
  const fetchUrls = [];
  const { MockAudioContext, createdContexts } = createMockScrubWebAudio({ state: 'suspended', bufferDuration: 4 });
  globalThis.AudioContext = MockAudioContext;
  globalThis.fetch = async (url) => {
    fetchUrls.push(url);
    return { ok: true, arrayBuffer: async () => new ArrayBuffer(16) };
  };

  const playlist = {
    ...makePlaylist([
      {
        id: 'box:c1',
        kind: 'box',
        clipNumber: 1,
        url: '/clips/c1.mp4',
        fullUrl: '/clips/c1.mp4',
        sourceStartSec: 0,
        sourceEndSec: 4,
        outputStartSec: 0,
        outputEndSec: 4,
        timelineStartFrame: 0,
        timelineFrames: 96,
      },
    ]),
    replacesClipAudio: true,
    audioTracks: [
      {
        slot: 'a1',
        url: '/audio/dialogue.wav',
        gainDb: 0,
        muted: false,
        solo: false,
        windows: [{ outputStartSec: 0, outputEndSec: 4, sourceStartSec: 0.5 }],
      },
      {
        slot: 'a2',
        url: '/audio/muted_bed.wav',
        gainDb: 0,
        muted: true,
        solo: false,
        windows: [{ outputStartSec: 0, outputEndSec: 4, sourceStartSec: 0 }],
      },
    ],
  };

  const player = new SequencePlayer(playlist, { volume: 0.75 });
  try {
    // Defaults to false
    assert.equal(player.audioScrubbing, false);

    // Disabled -> paused seek stays silent and does not fetch
    player.seek(1.0, { audition: true });
    assert.equal(fetchUrls.length, 0);
    assert.equal(createdContexts.length, 0);

    // Enable audio scrubbing; programmatic seek / currentTime setter stay silent by default
    player.audioScrubbing = true;
    assert.equal(player.audioScrubbing, true);
    player.seek(0.8);
    player.currentTime = 0.9;
    assert.equal(fetchUrls.length, 0, 'programmatic seek and currentTime setter do not audition');
    assert.equal(createdContexts.length, 0);

    // Explicit audition seek resumes suspended context and kicks off decode (silent until buffer ready)
    player.seek(1.0, { audition: true });
    assert.equal(createdContexts.length, 1);
    const ctx = createdContexts[0];
    assert.equal(ctx.resumeCalls, 1, 'suspended AudioContext is resumed on user-gesture seek');
    assert.deepEqual(fetchUrls, ['/audio/dialogue.wav'], 'muted track is skipped and only audible track is decoded');
    assert.equal(ctx.bufferSources.length, 0, 'stays silent until decoded buffer is ready');

    // Wait for async fetch + decodeAudioData
    await new Promise((r) => setTimeout(r, 0));

    // Second paused seek schedules a 60 ms Hann-windowed grain routed through _mixBus
    player.seek(1.5, { audition: true });
    assert.equal(ctx.bufferSources.length, 1);
    const src = ctx.bufferSources[0];
    assert.equal(src.started.length, 1);
    assert.equal(src.started[0].when, ctx.currentTime);
    assert.ok(Math.abs(src.started[0].offset - 2.0) < 1e-6, 'offset includes track window sourceStartSec (0.5 + 1.5)');
    assert.ok(Math.abs(src.started[0].duration - 0.06) < 1e-6, 'grain duration is 60 ms');

    const grainGain = src.connections[0];
    assert.equal(grainGain.connections[0], player._mixBus, 'grain routes through _mixBus so master volume/mute apply');
    assert.equal(grainGain.gain.curves.length, 1, 'Hann envelope curve applied via setValueCurveAtTime');
    const curve = grainGain.gain.curves[0].values;
    assert.equal(curve[0], 0, 'Hann envelope starts at 0');
    assert.equal(curve[curve.length - 1], 0, 'Hann envelope ends at 0');
    assert.ok(Math.abs(curve[Math.floor(curve.length / 2)] - 1) < 1e-5, 'Hann envelope peaks at track gain');
    assert.equal(player._masterGain.gain.value, 0.75, 'master gain applies playback volume');

    // Muted player suppresses scrub grains
    player.muted = true;
    player.seek(2.0, { audition: true });
    assert.equal(ctx.bufferSources.length, 1, 'muted player does not schedule scrub grains');
    player.muted = false;

    // Disabling audioScrubbing suppresses scrub grains
    player.audioScrubbing = false;
    player.seek(2.2, { audition: true });
    assert.equal(ctx.bufferSources.length, 1, 'disabled audioScrubbing does not schedule scrub grains');
  } finally {
    player.destroy();
    globalThis.AudioContext = prevAudioCtx;
    globalThis.fetch = prevFetch;
  }
});

test('SequencePlayer Web Audio scrubbing: cancels active grain on next seek, play(), and destroy(), clamps boundaries, evicts stale buffers, and degrades silently', async () => {
  const prevAudioCtx = globalThis.AudioContext;
  const prevFetch = globalThis.fetch;
  const { MockAudioContext, createdContexts } = createMockScrubWebAudio({ state: 'running', bufferDuration: 1.0 });
  globalThis.AudioContext = MockAudioContext;
  globalThis.fetch = async () => ({ ok: true, arrayBuffer: async () => new ArrayBuffer(16) });

  const playlist1 = makePlaylist([
    {
      id: 'box:c1',
      kind: 'box',
      clipNumber: 1,
      url: '/clips/c1.mp4',
      fullUrl: '/clips/c1.mp4',
      sourceStartSec: 0,
      sourceEndSec: 1.0,
      outputStartSec: 0,
      outputEndSec: 1.0,
      timelineStartFrame: 0,
      timelineFrames: 24,
    },
    {
      id: 'gap:1',
      kind: 'gap',
      outputStartSec: 1.0,
      outputEndSec: 2.0,
      sourceStartSec: 0,
      sourceEndSec: 1.0,
      timelineStartFrame: 24,
      timelineFrames: 24,
    },
  ]);

  const player = new SequencePlayer(playlist1, { audioScrubbing: true });
  try {
    // Prime cache for fallback clip audio
    player.seek(0.5, { audition: true });
    await new Promise((r) => setTimeout(r, 0));
    const ctx = createdContexts[0];

    // Seek schedules grain #1
    player.seek(0.4, { audition: true });
    assert.equal(ctx.bufferSources.length, 1);
    const grain1 = ctx.bufferSources[0];
    assert.equal(grain1.stopped, 0);

    // Next seek fades out & cancels grain #1 and clamps near clip boundary (0.98s -> 20ms remaining)
    player.seek(0.98, { audition: true });
    assert.equal(grain1.stopped, 1, 'next seek cancels previous active grain');
    assert.ok(grain1.stopWhen > ctx.currentTime, 'non-immediate cancel schedules fade-out stop');
    assert.ok(
      grain1.connections[0].gain.events.some((ev) => ev.type === 'ramp' && ev.value === 0),
      'non-immediate cancel ramps gain to 0 to avoid clicks',
    );
    assert.equal(ctx.bufferSources.length, 2);
    const grain2 = ctx.bufferSources[1];
    assert.ok(grain2.started[0].duration <= 0.025 && grain2.started[0].duration >= 0.015, 'clamps grain duration near clip end');

    // Seeking into gap cancels active grain and stays silent
    player.seek(1.5, { audition: true });
    assert.equal(grain2.stopped, 1, 'seeking into gap cancels active grain');
    assert.equal(ctx.bufferSources.length, 2, 'gap segment schedules no scrub grain');

    // play() cancels active grain
    player.seek(0.3, { audition: true });
    assert.equal(ctx.bufferSources.length, 3);
    const grain3 = ctx.bufferSources[2];
    await player.play();
    assert.equal(grain3.stopped, 1, 'play() cancels active scrub grain');
    player.pause();

    // updatePlaylist() evicts stale decoded buffers no longer in the playlist
    assert.equal(player._scrubAudioCache.has('/clips/c1.mp4'), true);
    const playlist2 = makePlaylist([
      {
        id: 'box:c2',
        kind: 'box',
        clipNumber: 1,
        url: '/clips/c2.mp4',
        fullUrl: '/clips/c2.mp4',
        sourceStartSec: 0,
        sourceEndSec: 1.0,
        outputStartSec: 0,
        outputEndSec: 1.0,
        timelineStartFrame: 0,
        timelineFrames: 24,
      },
    ]);
    player.updatePlaylist(playlist2);
    assert.equal(player._scrubAudioCache.has('/clips/c1.mp4'), false, 'stale buffer evicted when playlist changes');

    // Prime c2, start grain, verify destroy() cancels active grain immediately and clears cache
    player.seek(0.2, { audition: true });
    await new Promise((r) => setTimeout(r, 0));
    player.seek(0.25, { audition: true });
    const grain4 = ctx.bufferSources.at(-1);
    assert.equal(grain4.stopped, 0);
    player.destroy();
    assert.equal(grain4.stopped, 1, 'destroy() cancels active scrub grain');
    assert.equal(grain4.stopWhen, undefined, 'destroy() performs immediate stop');
    assert.equal(player._scrubAudioCache.size, 0, 'destroy() clears scrub buffer cache');

    // Silent degradation when decodeAudioData rejects
    const failAudio = createMockScrubWebAudio({ state: 'running', decodeReject: true });
    globalThis.AudioContext = failAudio.MockAudioContext;
    const failPlayer = new SequencePlayer(playlist2, { audioScrubbing: true });
    assert.doesNotThrow(() => failPlayer.seek(0.2, { audition: true }));
    await new Promise((r) => setTimeout(r, 0));
    assert.doesNotThrow(() => failPlayer.seek(0.4, { audition: true }));
    assert.equal(failAudio.createdContexts[0].bufferSources.length, 0);
    failPlayer.destroy();
  } finally {
    globalThis.AudioContext = prevAudioCtx;
    globalThis.fetch = prevFetch;
  }
});

test('SequencePlayer Web Audio scrubbing: continuous drag preserves grain on throttled ticks, caps/aborts fetches, supports seg.audioSource, reverse/playbackRate, solo/disabled tracks, LRU cap, and blocked AudioContext', async () => {
  const prevAudioCtx = globalThis.AudioContext;
  const prevFetch = globalThis.fetch;
  const prevPerfNow = performance.now;

  // 1) Continuous scrubbing: true drags keep active grain alive during throttled ticks & avoid duplicate settle blip
  {
    let fakeNow = 1000;
    performance.now = () => fakeNow;
    const { MockAudioContext, createdContexts } = createMockScrubWebAudio({ state: 'running', bufferDuration: 4.0 });
    globalThis.AudioContext = MockAudioContext;
    globalThis.fetch = async () => ({ ok: true, arrayBuffer: async () => new ArrayBuffer(16) });

    const playlist = makePlaylist([
      {
        id: 'box:c1', kind: 'box', clipNumber: 1,
        url: '/clips/c1.mp4', fullUrl: '/clips/c1.mp4',
        sourceStartSec: 0, sourceEndSec: 2, outputStartSec: 0, outputEndSec: 2,
        timelineStartFrame: 0, timelineFrames: 48,
      },
      {
        id: 'box:c2', kind: 'box', clipNumber: 2,
        url: '/clips/c2.mp4', fullUrl: '/clips/c2.mp4',
        sourceStartSec: 0, sourceEndSec: 2, outputStartSec: 2, outputEndSec: 4,
        timelineStartFrame: 48, timelineFrames: 48,
      },
    ]);
    const player = new SequencePlayer(playlist, { audioScrubbing: true });
    try {
      // Prime both clips
      player.seek(0.2, { audition: true });
      player.seek(2.2, { audition: true });
      await new Promise((r) => setTimeout(r, 0));
      const ctx = createdContexts[0];

      // Drag tick #1 at t=1100ms (past priming timestamp) starts grain #1
      fakeNow = 1100;
      player._seekInternal(0.5, { scrubbing: true, audition: true });
      assert.equal(ctx.bufferSources.length, 1);
      const grain1 = ctx.bufferSources[0];
      assert.equal(grain1.stopped, 0);

      // Drag tick #2 at t=1116ms (within 35 ms throttle) must NOT kill grain #1
      fakeNow = 1116;
      player._seekInternal(0.6, { scrubbing: true, audition: true });
      assert.equal(grain1.stopped, 0, 'throttled drag tick does not hard-kill active grain');
      assert.equal(ctx.bufferSources.length, 1);

      // Drag tick #3 at t=1140ms (past 35 ms throttle) fades out grain #1 and starts grain #2
      fakeNow = 1140;
      player._seekInternal(0.7, { scrubbing: true, audition: true });
      assert.equal(grain1.stopped, 1, 'unthrottled drag tick replaces active grain');
      assert.ok(grain1.stopWhen > ctx.currentTime, 'replacement uses fade-out stop');
      assert.equal(ctx.bufferSources.length, 2);

      // Cross-segment deferred scrub into cached c2 auditions once and settle timer does NOT duplicate it
      fakeNow = 1200;
      player._seekInternal(2.5, { scrubbing: true, audition: true });
      assert.equal(ctx.bufferSources.length, 3, 'cross-segment drag auditions cached c2');
      await new Promise((r) => setTimeout(r, 150));
      assert.equal(ctx.bufferSources.length, 3, 'settle timer does not play duplicate blip for already-auditioned target');
    } finally {
      player.destroy();
      performance.now = prevPerfNow;
      globalThis.AudioContext = prevAudioCtx;
      globalThis.fetch = prevFetch;
    }
  }

  // 2) Fetch concurrency cap, throttle across uncached clips, and stale in-flight abort on updatePlaylist()
  {
    let fakeNow = 2000;
    performance.now = () => fakeNow;
    const { MockAudioContext } = createMockScrubWebAudio({ state: 'running', bufferDuration: 2.0 });
    globalThis.AudioContext = MockAudioContext;
    const fetchLog = [];
    const resolvers = [];
    globalThis.fetch = (url, init) => new Promise((resolve) => {
      fetchLog.push({ url, signal: init?.signal });
      resolvers.push(() => resolve({ ok: true, arrayBuffer: async () => new ArrayBuffer(16) }));
    });

    const segs = Array.from({ length: 5 }, (_, i) => ({
      id: `box:u${i}`, kind: 'box', clipNumber: i + 1,
      url: `/clips/u${i}.mp4`, fullUrl: `/clips/u${i}.mp4`,
      sourceStartSec: 0, sourceEndSec: 1, outputStartSec: i, outputEndSec: i + 1,
      timelineStartFrame: i * 24, timelineFrames: 24,
    }));
    const player = new SequencePlayer(makePlaylist(segs), { audioScrubbing: true });
    try {
      // Rapid drag across 5 uncached clips at 8ms intervals (0..32ms < 35ms throttle): only 1 fetch fires
      for (let i = 0; i < 5; i++) {
        fakeNow = 2000 + i * 8;
        player._seekInternal(i + 0.5, { scrubbing: true, audition: true });
      }
      assert.equal(fetchLog.length, 1, 'throttle caps fetches across uncached clips during fast drag');

      // Advance past throttle for clips 1, 2, 3 -> concurrency cap of 2 holds
      fakeNow = 2100;
      player._seekInternal(1.5, { scrubbing: true, audition: true });
      fakeNow = 2200;
      player._seekInternal(2.5, { scrubbing: true, audition: true });
      assert.equal(fetchLog.length, 2, 'concurrency cap limits simultaneous in-flight fetches to 2');

      // Replace playlist while u0 and u1 are still in-flight -> aborted and never inserted into cache
      player.updatePlaylist(makePlaylist([{
        id: 'box:fresh', kind: 'box', clipNumber: 1,
        url: '/clips/fresh.mp4', fullUrl: '/clips/fresh.mp4',
        sourceStartSec: 0, sourceEndSec: 1, outputStartSec: 0, outputEndSec: 1,
        timelineStartFrame: 0, timelineFrames: 24,
      }]));
      assert.equal(fetchLog[0].signal?.aborted, true, 'stale in-flight fetch is aborted on updatePlaylist()');
      assert.equal(fetchLog[1].signal?.aborted, true, 'all stale in-flight fetches are aborted');
      // Resolve old fetches anyway (simulating fetch impl ignoring signal) -> stale guard blocks cache write
      for (const r of resolvers) r();
      await new Promise((r) => setTimeout(r, 0));
      assert.equal(player._scrubAudioCache.has('/clips/u0.mp4'), false, 'stale in-flight decode is not written to cache');
      assert.equal(player._scrubAudioCache.has('/clips/u1.mp4'), false);
    } finally {
      player.destroy();
      performance.now = prevPerfNow;
      globalThis.AudioContext = prevAudioCtx;
      globalThis.fetch = prevFetch;
    }
  }

  // 3) #776 seg.audioSource override + seg.reverse clamping + seg.playbackRate + solo/disabled tracks
  {
    const { MockAudioContext, createdContexts } = createMockScrubWebAudio({ state: 'running', bufferDuration: 10.0 });
    globalThis.AudioContext = MockAudioContext;
    const fetched = [];
    globalThis.fetch = async (url) => {
      fetched.push(url);
      return { ok: true, arrayBuffer: async () => new ArrayBuffer(16) };
    };

    const playlist = makePlaylist([
      {
        id: 'box:ov', kind: 'box', clipNumber: 1,
        url: '/clips/visual.mp4', fullUrl: '/clips/visual.mp4',
        sourceStartSec: 0, sourceEndSec: 2, outputStartSec: 0, outputEndSec: 2,
        timelineStartFrame: 0, timelineFrames: 48,
        audioSource: {
          boxId: 'a_src',
          url: '/clips/overlap_sound.mp4',
          fullUrl: '/clips/overlap_sound.mp4',
          sourceStartSec: 3.0,
          sourceEndSec: 5.0,
          outputStartSec: 0,
          outputEndSec: 2,
        },
      },
      {
        id: 'box:rev', kind: 'box', clipNumber: 2,
        url: '/clips/rev.mp4', fullUrl: '/clips/rev.mp4',
        sourceStartSec: 1.0, sourceEndSec: 3.0, outputStartSec: 2, outputEndSec: 4,
        timelineStartFrame: 48, timelineFrames: 48,
        reverse: true,
      },
      {
        id: 'box:fast', kind: 'box', clipNumber: 3,
        url: '/clips/fast.mp4', fullUrl: '/clips/fast.mp4',
        sourceStartSec: 0.5, sourceEndSec: 4.5, outputStartSec: 4, outputEndSec: 6,
        timelineStartFrame: 96, timelineFrames: 48,
        playbackRate: 2,
      },
    ]);
    const player = new SequencePlayer(playlist, { audioScrubbing: true });
    try {
      // #776 seg.audioSource: fetches overlap_sound.mp4 instead of visual.mp4, and retains it across updatePlaylist
      player.seek(0.5, { audition: true });
      await new Promise((r) => setTimeout(r, 0));
      assert.deepEqual(fetched, ['/clips/overlap_sound.mp4'], 'auditions seg.audioSource instead of visual clip URL');
      player.seek(0.5, { audition: true });
      const ctx = createdContexts[0];
      assert.ok(Math.abs(ctx.bufferSources[0].started[0].offset - 3.5) < 1e-6, 'uses seg.audioSource sourceStartSec + localOffset');
      player.updatePlaylist({ ...playlist, key: 'retain-audio-source' });
      assert.equal(player._scrubAudioCache.has('/clips/overlap_sound.mp4'), true, 'eviction retains seg.audioSource URLs');

      // Reversed clip at very start (localOffset = 0 -> sourceOffset = 3.0 = sourceEndSec):
      // offset must be shifted backward inside [1.0, 3.0] so offset + duration <= sourceEndSec
      player.seek(2.0, { audition: true });
      await new Promise((r) => setTimeout(r, 0));
      player.seek(2.0, { audition: true });
      const revStart = ctx.bufferSources.at(-1).started[0];
      assert.ok(revStart.offset >= 1.0 - 1e-6, 'reversed clip offset stays >= sourceStartSec');
      assert.ok(revStart.offset + revStart.duration <= 3.0 + 1e-6, 'reversed clip grain never reads past sourceEndSec');

      // Retimed clip (playbackRate = 2): localOffset = 0.5s -> sourceOffset = 0.5 + 0.5*2 = 1.5s
      player.seek(4.5, { audition: true });
      await new Promise((r) => setTimeout(r, 0));
      player.seek(4.5, { audition: true });
      const fastStart = ctx.bufferSources.at(-1).started[0];
      assert.ok(Math.abs(fastStart.offset - 1.5) < 1e-6, 'playbackRate scales sourceOffset');

      // Solo & disabled audioTracks gating
      fetched.length = 0;
      player.updatePlaylist({
        ...playlist,
        key: 'solo-disabled-test',
        replacesClipAudio: true,
        audioTracks: [
          { slot: 'a1', url: '/audio/normal.wav', gainDb: 0, muted: false, solo: false, disabled: false, windows: [{ outputStartSec: 0, outputEndSec: 4, sourceStartSec: 0 }] },
          { slot: 'a2', url: '/audio/soloed.wav', gainDb: 0, muted: false, solo: true, disabled: false, windows: [{ outputStartSec: 0, outputEndSec: 4, sourceStartSec: 0 }] },
          { slot: 'a3', url: '/audio/disabled_solo.wav', gainDb: 0, muted: false, solo: true, disabled: true, windows: [{ outputStartSec: 0, outputEndSec: 4, sourceStartSec: 0 }] },
        ],
      });
      player.seek(1.0, { audition: true });
      await new Promise((r) => setTimeout(r, 0));
      assert.deepEqual(fetched, ['/audio/soloed.wav'], 'solo mutes non-solo track and disabled track is excluded');
    } finally {
      player.destroy();
      globalThis.AudioContext = prevAudioCtx;
      globalThis.fetch = prevFetch;
    }
  }

  // 4) LRU cache cap (12) + blocked suspended/closed AudioContext guard
  {
    const { MockAudioContext } = createMockScrubWebAudio({ state: 'running', bufferDuration: 1.0 });
    globalThis.AudioContext = MockAudioContext;
    globalThis.fetch = async () => ({ ok: true, arrayBuffer: async () => new ArrayBuffer(16) });

    const manySegs = Array.from({ length: 14 }, (_, i) => ({
      id: `box:m${i}`, kind: 'box', clipNumber: i + 1,
      url: `/clips/m${i}.mp4`, fullUrl: `/clips/m${i}.mp4`,
      sourceStartSec: 0, sourceEndSec: 1, outputStartSec: i, outputEndSec: i + 1,
      timelineStartFrame: i * 24, timelineFrames: 24,
    }));
    const player = new SequencePlayer(makePlaylist(manySegs), { audioScrubbing: true });
    try {
      for (let i = 0; i < 14; i++) {
        player.seek(i + 0.5, { audition: true });
        await new Promise((r) => setTimeout(r, 0));
      }
      assert.equal(player._scrubAudioCache.size, 12, 'LRU cache is capped at 12 buffers');
      assert.equal(player._scrubAudioCache.has('/clips/m0.mp4'), false, 'oldest buffer evicted by LRU');
      assert.equal(player._scrubAudioCache.has('/clips/m1.mp4'), false, 'second-oldest buffer evicted by LRU');
      assert.equal(player._scrubAudioCache.has('/clips/m13.mp4'), true, 'most-recent buffer retained');
    } finally {
      player.destroy();
    }

    // Blocked autoplay: AudioContext remains suspended after resume() -> no orphan nodes scheduled
    const blockedAudio = createMockScrubWebAudio({ state: 'suspended', keepSuspended: true, bufferDuration: 1.0 });
    globalThis.AudioContext = blockedAudio.MockAudioContext;
    const blockedPlayer = new SequencePlayer(makePlaylist([manySegs[0]]), { audioScrubbing: true });
    try {
      blockedPlayer.seek(0.5, { audition: true });
      await new Promise((r) => setTimeout(r, 0));
      blockedPlayer.seek(0.6, { audition: true });
      const bCtx = blockedAudio.createdContexts[0];
      assert.equal(bCtx.resumeCalls, 2);
      assert.equal(bCtx.bufferSources.length, 0, 'suspended AudioContext does not queue orphan BufferSourceNodes');
      // Closed context also bails safely
      bCtx.state = 'closed';
      assert.doesNotThrow(() => blockedPlayer.seek(0.7, { audition: true }));
      assert.equal(bCtx.bufferSources.length, 0);
    } finally {
      blockedPlayer.destroy();
      globalThis.AudioContext = prevAudioCtx;
      globalThis.fetch = prevFetch;
    }
  }
});

test('SequencePlayer Web Audio scrubbing: cancels active setValueCurveAtTime mid-grain cleanly via cancelAndHoldAtTime and cancelScheduledValues(0) fallback', async () => {
  const prevAudioCtx = globalThis.AudioContext;
  const prevFetch = globalThis.fetch;
  const prevPerfNow = performance.now;

  const playlist = makePlaylist([
    {
      id: 'box:c1', kind: 'box', clipNumber: 1,
      url: '/clips/c1.mp4', fullUrl: '/clips/c1.mp4',
      sourceStartSec: 0, sourceEndSec: 2, outputStartSec: 0, outputEndSec: 2,
      timelineStartFrame: 0, timelineFrames: 48,
    },
  ]);

  // 1) Preferred path: cancelAndHoldAtTime(now) + linearRampToValueAtTime(0, now + 4ms)
  {
    let fakeNow = 1000;
    performance.now = () => fakeNow;
    const { MockAudioContext, createdContexts } = createMockScrubWebAudio({
      state: 'running',
      bufferDuration: 2.0,
      supportCancelAndHold: true,
    });
    globalThis.AudioContext = MockAudioContext;
    globalThis.fetch = async () => ({ ok: true, arrayBuffer: async () => new ArrayBuffer(16) });

    const player = new SequencePlayer(playlist, { audioScrubbing: true });
    try {
      player.seek(0.2, { audition: true });
      await new Promise((r) => setTimeout(r, 0));
      const ctx = createdContexts[0];

      // Start grain #1 at ctx.currentTime = 1.25 (60ms Hann curve: [1.25, 1.31])
      fakeNow = 1100;
      player._seekInternal(0.5, { scrubbing: true, audition: true });
      assert.equal(ctx.bufferSources.length, 1);
      const grain1 = ctx.bufferSources[0];
      const gain1 = grain1.connections[0].gain;
      assert.equal(gain1.curves.length, 1);

      // Guard: MockAudioParam rejects scheduling inside an active curve after cancelScheduledValues(now)
      const probeGain = ctx.createGain().gain;
      probeGain.setValueCurveAtTime(new Float32Array([0, 1, 0]), 1.25, 0.06);
      probeGain.cancelScheduledValues(1.285);
      assert.throws(() => probeGain.setValueAtTime(0.5, 1.285), { name: 'NotSupportedError' });
      assert.throws(() => probeGain.linearRampToValueAtTime(0, 1.289), { name: 'NotSupportedError' });

      // Advance audio clock 35ms into the 60ms curve (startTime < now < startTime + 0.06)
      ctx.currentTime = 1.285;
      fakeNow = 1140;
      player._seekInternal(0.7, { scrubbing: true, audition: true });

      assert.equal(grain1.stopped, 1, 'mid-curve replacement cancels active grain');
      assert.ok(
        Math.abs(grain1.stopWhen - (1.285 + 0.004)) < 1e-6,
        'uses smooth fade-out stop instead of falling into hard-stop catch',
      );
      assert.deepEqual(
        gain1.events.map((e) => e.type),
        ['cancelAndHold', 'ramp'],
        'prefers cancelAndHoldAtTime(now) followed by linearRampToValueAtTime(0, ...)',
      );
      assert.equal(gain1.events[0].time, 1.285);
      assert.equal(gain1.events[1].value, 0);
      assert.ok(Math.abs(gain1.events[1].time - 1.289) < 1e-6);
    } finally {
      player.destroy();
      performance.now = prevPerfNow;
      globalThis.AudioContext = prevAudioCtx;
      globalThis.fetch = prevFetch;
    }
  }

  // 2) Fallback path when cancelAndHoldAtTime is unavailable: capture currentVal before cancelScheduledValues(0)
  {
    let fakeNow = 2000;
    performance.now = () => fakeNow;
    const { MockAudioContext, createdContexts } = createMockScrubWebAudio({
      state: 'running',
      bufferDuration: 2.0,
      supportCancelAndHold: false,
    });
    globalThis.AudioContext = MockAudioContext;
    globalThis.fetch = async () => ({ ok: true, arrayBuffer: async () => new ArrayBuffer(16) });

    const player = new SequencePlayer(playlist, { audioScrubbing: true });
    try {
      player.seek(0.2, { audition: true });
      await new Promise((r) => setTimeout(r, 0));
      const ctx = createdContexts[0];

      fakeNow = 2100;
      player._seekInternal(0.5, { scrubbing: true, audition: true });
      assert.equal(ctx.bufferSources.length, 1);
      const grain1 = ctx.bufferSources[0];
      const gain1 = grain1.connections[0].gain;
      assert.equal(typeof gain1.cancelAndHoldAtTime, 'undefined');

      // Simulate instantaneous mid-curve gain value before cancellation
      gain1.value = 0.72;
      ctx.currentTime = 1.285;
      fakeNow = 2140;
      player._seekInternal(0.7, { scrubbing: true, audition: true });

      assert.equal(grain1.stopped, 1, 'fallback mid-curve replacement cancels active grain');
      assert.ok(
        Math.abs(grain1.stopWhen - (1.285 + 0.004)) < 1e-6,
        'fallback uses smooth fade-out stop instead of hard-stop catch',
      );
      assert.deepEqual(
        gain1.events.map((e) => e.type),
        ['cancel', 'set', 'ramp'],
        'fallback calls cancelScheduledValues(0), setValueAtTime(currentVal, now), linearRampToValueAtTime(0, ...)',
      );
      assert.equal(gain1.events[0].time, 0, 'passes 0 to cancelScheduledValues to clear active curve');
      assert.equal(gain1.events[1].value, 0.72, 'captures currentVal before cancelScheduledValues(0)');
      assert.equal(gain1.events[1].time, 1.285);
      assert.equal(gain1.events[2].value, 0);
      assert.ok(Math.abs(gain1.events[2].time - 1.289) < 1e-6);
    } finally {
      player.destroy();
      performance.now = prevPerfNow;
      globalThis.AudioContext = prevAudioCtx;
      globalThis.fetch = prevFetch;
    }
  }
});

