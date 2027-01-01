import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom, findAll} from '../web/fake_dom.mjs';

installDom();

const activeObservers = [];
class FakeResizeObserver {
  constructor(callback) {
    this.callback = callback;
    this.observed = new Set();
    this.disconnected = false;
    activeObservers.push(this);
  }
  observe(el) { this.observed.add(el); }
  unobserve(el) { this.observed.delete(el); }
  disconnect() { this.disconnected = true; this.observed.clear(); }
  trigger() { if (!this.disconnected) this.callback([]); }
}
globalThis.ResizeObserver = FakeResizeObserver;

const baseCreateElement = document.createElement;
function enhanceNode(node, tag) {
  node.matches = (selector) => {
    if (selector === 'video') return node.tagName === 'VIDEO';
    if (selector === 'audio') return node.tagName === 'AUDIO';
    if (selector === 'video:not(.h3cx-live)') return node.tagName === 'VIDEO' && !node.classList.contains('h3cx-live');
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
    node.duration = 4;
    node.readyState = 2;
    node.videoWidth = 0;
    node.videoHeight = 0;
    Object.defineProperty(node, 'src', {
      configurable: true,
      get() { return this.getAttribute('src') ?? ''; },
      set(val) { this.setAttribute('src', val); },
    });
    node.play = () => { node.paused = false; node.ended = false; return Promise.resolve(); };
    node.pause = () => { node.paused = true; };
    node.load = () => {};
  }
  return node;
}
document.createElement = (tag) => enhanceNode(baseCreateElement(tag), tag);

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

const {SingleClipStage} = await import('../../web/h3c_stage_viewport.mjs');
const {SequencePlayer} = await import('../../web/h3c_sequence_player.mjs');
const {ComparePlayer} = await import('../../web/h3c_compare_player.mjs');
const {Studio} = await import('../../web/h3c_studio.mjs');

function mockRect(el, width, height, left = 0, top = 0) {
  el.getBoundingClientRect = () => ({left, top, width, height, right: left + width, bottom: top + height});
}

function approx(actual, expected, eps = 1e-3) {
  assert.ok(Math.abs(actual - expected) <= eps, `expected ${actual} ≈ ${expected} (eps=${eps})`);
}

function makePlaylist() {
  return {
    mode: 'full',
    segments: [{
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
    }],
    audioTracks: [],
    cutTransitions: [],
    replacesClipAudio: false,
    totalDuration: 2,
    totalFrames: 48,
    renderedBoxes: 1,
    totalBoxes: 1,
    hasOverlapApprox: false,
    hasPendingBridge: false,
    clock: [],
    key: 'full|/view/clip1.mp4',
  };
}

function assertOnlyLabeledZoomOptions(selectEl, expectedLabels) {
  const options = selectEl.children.filter((c) => c.tagName === 'OPTION');
  assert.deepEqual(options.map((o) => o.textContent), expectedLabels);
  for (const opt of options) {
    assert.ok(opt.textContent.trim().length > 0, 'zoom <select> must never contain a blank <option>');
  }
}

test('Zoom <select> has zero blank custom <option> entries at presets and attaches/detaches dynamically', () => {
  const seq = new SequencePlayer(makePlaylist(), {width: 1280, height: 720});
  const cmp = new ComparePlayer({srcA: '/view/a.mp4', srcB: '/view/b.mp4'});
  const single = new SingleClipStage(document.createElement('video'));

  for (const player of [seq, cmp, single]) {
    assert.equal(player._zoomSelect.getAttribute('aria-label'), 'Viewer zoom');
    assert.equal(player._guideSelect.getAttribute('aria-label'), 'Framing guides');
    assertOnlyLabeledZoomOptions(player._zoomSelect, ['Fit (100%)', '50%', '150%', '200%', '400%']);

    // Custom wheel zoom attaches a labeled custom option
    player.setViewerZoom(1.35);
    assert.equal(player._zoomSelect.value, 'custom');
    assertOnlyLabeledZoomOptions(player._zoomSelect, ['Fit (100%)', '50%', '150%', '200%', '400%', '135%']);

    // Returning to a preset removes the custom option completely
    player.setViewerZoom(2);
    assert.equal(player._zoomSelect.value, '2');
    assertOnlyLabeledZoomOptions(player._zoomSelect, ['Fit (100%)', '50%', '150%', '200%', '400%']);

    player.resetViewerZoom();
    assert.equal(player._zoomSelect.value, 'fit');
    assertOnlyLabeledZoomOptions(player._zoomSelect, ['Fit (100%)', '50%', '150%', '200%', '400%']);
  }

  seq.destroy();
  cmp.destroy();
  single.destroy();
});

test('ComparePlayer synchronizes zoom/pan across paneA, paneB, and leadWraps while keeping divider drag & keyboard independent', () => {
  const prefs = [];
  const player = new ComparePlayer({
    srcA: '/view/a.mp4',
    srcB: '/view/b.mp4',
    layout: 'wipe',
    wipe: 50,
    viewerZoom: 2,
    viewerGuide: 'thirds',
    onViewerPrefsChange: (p) => prefs.push(p),
  });
  mockRect(player.stage, 800, 450);
  mockRect(player.paneA, 800, 450);
  mockRect(player.paneB, 800, 450);
  player.videoA.videoWidth = 1280;
  player.videoA.videoHeight = 720;
  player.videoB.videoWidth = 1280;
  player.videoB.videoHeight = 720;
  player.syncViewerLayout();

  // Both videoA/leadWrapA and videoB/leadWrapB live inside viewportA/viewportB
  assert.equal(player.videoA.parentNode, player.viewportA);
  assert.equal(player.leadWrapA.parentNode, player.viewportA);
  assert.equal(player.guidesSvgA.parentNode, player.viewportA);
  assert.equal(player.videoB.parentNode, player.viewportB);
  assert.equal(player.leadWrapB.parentNode, player.viewportB);
  assert.equal(player.guidesSvgB.parentNode, player.viewportB);
  assert.equal(player.viewportA.style.transform, 'translate(0px, 0px) scale(2)');
  assert.equal(player.viewportB.style.transform, 'translate(0px, 0px) scale(2)');

  // 1) Dragging the stage pans both paneA and paneB in lockstep without moving wipe divider
  player.stage.dispatchEvent({type: 'pointerdown', button: 0, pointerId: 1, clientX: 200, clientY: 200, target: player.stage});
  player.stage.dispatchEvent({type: 'pointermove', pointerId: 1, clientX: 320, clientY: 260, preventDefault() {}});
  player.stage.dispatchEvent({type: 'pointerup', pointerId: 1});
  assert.equal(player.panX, 120);
  assert.equal(player.panY, 60);
  assert.equal(player.viewportA.style.transform, 'translate(120px, 60px) scale(2)');
  assert.equal(player.viewportB.style.transform, 'translate(120px, 60px) scale(2)');
  assert.equal(player.wipe, 50, 'panning the stage must not move the wipe divider');

  // Immediate click after pan drag is suppressed so wipe does not jump
  player.stage.dispatchEvent({type: 'click', button: 0, clientX: 100, target: player.stage});
  assert.equal(player.wipe, 50, 'post-pan click must not jump wipe position');

  // 2) Dragging this.divider moves wipe cleanly without panning or capturing stage pointer
  player.stage.capturedPointers.length = 0;
  player.divider.dispatchEvent({type: 'pointerdown', button: 0, pointerId: 2, clientX: 600, target: player.divider, preventDefault() {}});
  // Simulate bubbling pointerdown to stage
  player.stage.dispatchEvent({type: 'pointerdown', button: 0, pointerId: 2, clientX: 600, target: player.divider});
  assert.deepEqual(player.stage.capturedPointers, [], 'stage pan must not capture pointer when divider is dragged');
  assert.deepEqual(player.divider.capturedPointers, [2]);
  player.divider.dispatchEvent({type: 'pointermove', pointerId: 2, clientX: 640});
  player.divider.dispatchEvent({type: 'pointerup', pointerId: 2});
  assert.equal(player.wipe, 80);
  assert.equal(player.panX, 120, 'dragging divider must preserve panX');
  assert.equal(player.panY, 60, 'dragging divider must preserve panY');

  // 3) Keyboard slider on divider works independently while zoomed
  player.divider.dispatchEvent({type: 'keydown', key: 'ArrowLeft', preventDefault() {}, stopPropagation() {}});
  assert.equal(player.wipe, 78);

  // 4) Side-by-side layout renders per-pane aligned SVG guides and keeps synchronized transforms
  mockRect(player.paneA, 398, 450, 0, 0);
  mockRect(player.paneB, 398, 450, 402, 0);
  player.setLayout('side-by-side');
  assert.equal(player.guidesSvgA.getAttribute('viewBox'), '0 0 398 450');
  assert.equal(player.guidesSvgB.getAttribute('viewBox'), '0 0 398 450');
  assert.equal(player.guidesSvgA.children.length, 4);
  assert.equal(player.guidesSvgB.children.length, 4);
  // 16:9 video inside 398x450 -> letterboxed to 398x223.875, top = 113.0625
  const expectedTop = (450 - (398 / (1280 / 720))) / 2;
  approx(Number(player.guidesSvgA.children[0].getAttribute('y1')), expectedTop);
  approx(Number(player.guidesSvgB.children[0].getAttribute('y1')), expectedTop);
  assert.equal(player.viewportA.style.transform, player.viewportB.style.transform);

  // 5) Flip layout preserves synchronized zoom/pan and double-click resets to Fit
  player.setLayout('flip');
  assert.equal(player.viewerZoom, 2);
  player.stage.dispatchEvent({type: 'dblclick', target: player.stage, preventDefault() {}});
  assert.equal(player.viewerZoom, 'fit');
  assert.equal(player.panX, 0);
  assert.equal(player.panY, 0);
  assert.equal(player.viewportA.style.transform, '');
  assert.equal(player.viewportB.style.transform, '');
  assert.deepEqual(prefs.at(-1), {viewerZoom: 'fit', viewerGuide: 'thirds'});

  player.destroy();
});

test('SingleClipStage supports wheel zoom, drag pan, dblclick reset, and aligned SVG guides', () => {
  const prefs = [];
  const video = document.createElement('video');
  video.controls = true;
  const stage = new SingleClipStage(video, {
    viewerZoom: 'fit',
    viewerGuide: 'safe',
    onViewerPrefsChange: (p) => prefs.push(p),
  });
  mockRect(stage._stage, 800, 450);
  video.videoWidth = 720;
  video.videoHeight = 1280;
  video.dispatchEvent({type: 'loadedmetadata'});

  // Safe 90/80 rects aligned to pillarboxed 9:16 content rect
  assert.equal(stage._guidesSvg.getAttribute('hidden'), null);
  assert.equal(stage._guidesSvg.children.length, 2);
  const rect = stage.getGuideRect();
  approx(rect.width, 450 * (720 / 1280));
  approx(rect.height, 450);

  // Wheel zoom in, then pan vertically, then double-click to reset
  stage._stage.dispatchEvent({type: 'wheel', deltaY: -200, deltaMode: 0, preventDefault() {}});
  assert.ok(typeof stage.viewerZoom === 'number' && stage.viewerZoom > 1);
  stage.setViewerZoom(2);
  stage._stage.dispatchEvent({type: 'pointerdown', button: 0, pointerId: 7, clientX: 100, clientY: 100});
  stage._stage.dispatchEvent({type: 'pointermove', pointerId: 7, clientX: 150, clientY: 200, preventDefault() {}});
  stage._stage.dispatchEvent({type: 'pointerup', pointerId: 7});
  assert.equal(stage.panX, 0, 'pillarboxed 9:16 at 2x still fits horizontally inside 800px');
  assert.equal(stage.panY, 100);

  stage._stage.dispatchEvent({type: 'dblclick', preventDefault() {}});
  assert.equal(stage.viewerZoom, 'fit');
  assert.equal(stage.panY, 0);
  assert.deepEqual(prefs.at(-1), {viewerZoom: 'fit', viewerGuide: 'safe'});

  stage.destroy();
});

test('Studio preserves layout.viewerZoom and layout.viewerGuide across Sequence, Compare, and Take/Bridge/Patch views and enforces overlay guardrails', () => {
  const studio = Object.create(Studio.prototype);
  studio.root = document.createElement('div');
  studio.stage = document.createElement('div');
  studio.screen = document.createElement('div');
  studio.layout = {viewerZoom: 'fit', viewerGuide: 'off'};
  let saveCount = 0;
  studio._scheduleSaveLayout = () => { saveCount += 1; };
  studio.syncPlayhead = () => {};
  studio.syncTransport = () => {};
  studio.syncVideoLoop = () => {};
  studio.effectiveLoopPlayback = () => false;
  studio._effectivePlaybackRate = () => 1;
  studio._compareCandidatesFor = () => ({candidates: [], indexA: 0, indexB: 0});
  studio._compareLeadInFor = () => null;
  studio._compareRangeFor = () => null;
  studio.isTimelineExpanded = () => false;
  studio.moving = false;
  studio.view = 'take';
  studio.inspectorTarget = {kind: 'patch', boxId: 'c1', patchId: 'p1'};
  studio.patchInspector = {_maskOpen: false};
  studio._stageAnnotations = {isOpen: () => false};
  studio.host = {
    editor: {
      state: {boxes: [{id: 'c1', frames: 48, exact: true, prompt: 'Test'}]},
      selected: 0,
      setPlayhead() {},
    },
    timelineSize: () => [1280, 720],
  };
  let maskSyncCalls = 0;
  studio.syncStageMaskPreview = () => { maskSyncCalls += 1; };
  studio.refreshPlayer = () => {};

  // 1) Sequence mode: set 200% zoom and Rule of Thirds -> persists to studio.layout
  const seq = studio.showSequence(makePlaylist());
  seq.setViewerZoom(2);
  seq.setViewerGuide('thirds');
  assert.equal(studio.layout.viewerZoom, 2);
  assert.equal(studio.layout.viewerGuide, 'thirds');
  assert.ok(saveCount >= 2);
  assert.equal(Studio.prototype._canShowStageMaskPreview.call(studio), false);

  // 2) Switch to Compare mode -> inherits 200% zoom and Rule of Thirds
  const cmp = studio.showCompare('/view/a.mp4', '/view/b.mp4', {boxId: 'c1'});
  assert.equal(studio.sequencePlayer, null);
  assert.equal(cmp.viewerZoom, 2);
  assert.equal(cmp.viewerGuide, 'thirds');
  cmp.setViewerZoom(1.5);
  cmp.setViewerGuide('safe');
  assert.equal(studio.layout.viewerZoom, 1.5);
  assert.equal(studio.layout.viewerGuide, 'safe');

  // 3) Switch to single-clip Take view -> inherits 150% zoom and Safe 90/80
  studio.showVideo('/view/take1.mp4', {view: 'take', box: 'c1'});
  assert.equal(studio.comparePlayer, null);
  assert.ok(studio.videoStage);
  assert.equal(studio.videoStage.viewerZoom, 1.5);
  assert.equal(studio.videoStage.viewerGuide, 'safe');
  assert.equal(studio.activeVideo().src, '/view/take1.mp4');
  // Passive stage mask preview is suppressed while single-clip Take is zoomed
  assert.equal(Studio.prototype._canShowStageMaskPreview.call(studio), false);

  // 4) Switch to Bridge and Patch clips -> preserves zoom & guide
  studio.showVideo('/view/bridge1.mp4', {view: 'bridge', box: 'c1'});
  assert.equal(studio.videoStage.viewerZoom, 1.5);
  assert.equal(studio.videoStage.viewerGuide, 'safe');
  studio.videoStage.setViewerGuide('crosshair');
  assert.equal(studio.layout.viewerGuide, 'crosshair');

  studio.showVideo('/view/patch1.mp4', {view: 'chosen', box: 'c1'});
  assert.equal(studio.videoStage.viewerZoom, 1.5);
  assert.equal(studio.videoStage.viewerGuide, 'crosshair');

  // 5) Opening stage overlay resets active single-clip viewport to Fit without overwriting persisted layout
  studio.patchInspector._maskOpen = true;
  studio.setForceBaseTake(true);
  assert.equal(studio.videoStage.viewerZoom, 'fit');
  assert.equal(studio.layout.viewerZoom, 1.5, 'overlay reset must not overwrite persisted layout.viewerZoom');
  // While overlay is open, zooming is blocked
  studio.videoStage.setViewerZoom(2);
  assert.equal(studio.videoStage.viewerZoom, 'fit');

  // Closing overlay and resetting to Fit re-enables passive stage mask preview
  studio.patchInspector._maskOpen = false;
  studio.view = 'take';
  studio.showVideo('/view/take1.mp4', {view: 'take', box: 'c1'});
  studio.videoStage.resetViewerZoom({emit: false});
  assert.equal(Studio.prototype._canShowStageMaskPreview.call(studio), true);
  assert.ok(maskSyncCalls > 0);

  studio.setScreen();
  assert.equal(studio.videoStage, null);
});
