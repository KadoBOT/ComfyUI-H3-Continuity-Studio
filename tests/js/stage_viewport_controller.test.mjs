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
const docListeners = new Map();
const baseDocAdd = document.addEventListener?.bind(document);
const baseDocRemove = document.removeEventListener?.bind(document);
document.addEventListener = (type, fn, opts) => {
  if (!docListeners.has(type)) docListeners.set(type, []);
  docListeners.get(type).push(fn);
  baseDocAdd?.(type, fn, opts);
};
document.removeEventListener = (type, fn, opts) => {
  docListeners.set(type, (docListeners.get(type) ?? []).filter((f) => f !== fn));
  baseDocRemove?.(type, fn, opts);
};
function totalListenerCount(map) {
  let count = 0;
  for (const list of map.values()) count += list.length;
  return count;
}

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
  SingleClipStage,
  StageViewportController,
  computeViewerContentRect,
  ensureStageViewportStyle,
} = await import('../../web/h3c_stage_viewport.mjs');
const {SequencePlayer} = await import('../../web/h3c_sequence_player.mjs');
const {ComparePlayer} = await import('../../web/h3c_compare_player.mjs');
const {Studio} = await import('../../web/h3c_studio.mjs');
const {PatchInspector} = await import('../../web/h3c_patch_inspector.mjs');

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

test('SingleClipStage suppresses post-pan capture-phase clicks without blocking normal clicks', () => {
  const video = document.createElement('video');
  video.videoWidth = 1280;
  video.videoHeight = 720;
  const stage = new SingleClipStage(video, {viewerZoom: 2});
  mockRect(stage._stage, 800, 450);
  stage.syncViewerLayout();

  // Drag >= 4px to arm click suppression
  stage._stage.dispatchEvent({type: 'pointerdown', button: 0, pointerId: 3, clientX: 200, clientY: 200});
  stage._stage.dispatchEvent({type: 'pointermove', pointerId: 3, clientX: 240, clientY: 215, preventDefault() {}});
  stage._stage.dispatchEvent({type: 'pointerup', pointerId: 3});

  let prevented = false;
  let stopped = false;
  stage._stage.dispatchEvent({
    type: 'click',
    preventDefault() { prevented = true; },
    stopPropagation() { stopped = true; },
  });
  assert.equal(prevented, true, 'post-pan click must be prevented in capture phase');
  assert.equal(stopped, true, 'post-pan click must stop propagation in capture phase');

  // Subsequent normal click is not suppressed
  prevented = false;
  stopped = false;
  stage._stage.dispatchEvent({
    type: 'click',
    preventDefault() { prevented = true; },
    stopPropagation() { stopped = true; },
  });
  assert.equal(prevented, false);
  assert.equal(stopped, false);

  stage.destroy();
});

test('SingleClipStage.destroy(), ComparePlayer.destroy(), and StageViewportController.destroy() clean up observers, listeners, videos, and are post-destroy no-ops', () => {
  const baseWin = totalListenerCount(winListeners);
  const baseDoc = totalListenerCount(docListeners);
  const baseFullscreen = (docListeners.get('fullscreenchange') ?? []).length;

  // 1) SingleClipStage
  const obsStartSingle = activeObservers.length;
  const singlePrefs = [];
  const video = document.createElement('video');
  video.src = '/view/take1.mp4';
  video.play();
  assert.equal(video.paused, false);
  const single = new SingleClipStage(video, {
    viewerZoom: 2,
    viewerGuide: 'thirds',
    onViewerPrefsChange: (p) => singlePrefs.push(p),
  });
  assert.ok(activeObservers.length > obsStartSingle);
  assert.ok((docListeners.get('fullscreenchange') ?? []).length > baseFullscreen);

  single.destroy();
  for (const obs of activeObservers.slice(obsStartSingle)) {
    assert.equal(obs.disconnected, true, 'SingleClipStage ResizeObserver must disconnect on destroy');
  }
  assert.equal(totalListenerCount(winListeners), baseWin, 'SingleClipStage must leak zero window listeners');
  assert.equal(totalListenerCount(docListeners), baseDoc, 'SingleClipStage must leak zero document listeners');
  assert.equal((docListeners.get('fullscreenchange') ?? []).length, baseFullscreen);
  assert.equal(video.src, '');
  assert.equal(video.paused, true);
  assert.equal(single._viewportController, null);

  // Post-destroy calls must be safe no-ops
  const prefCountBeforeSingle = singlePrefs.length;
  single.setViewerZoom(4);
  single.setViewerGuide('safe');
  assert.equal(single.resetViewerZoom(), false);
  single.syncViewerLayout();
  assert.equal(singlePrefs.length, prefCountBeforeSingle);
  assert.equal(single.viewerZoom, 'fit');
  assert.equal(single.viewerGuide, 'off');

  // 2) Direct StageViewportController post-destroy no-op safety
  const ctrlPrefs = [];
  const ctrlStage = document.createElement('div');
  const ctrlViewport = document.createElement('div');
  const ctrl = new StageViewportController({
    stage: ctrlStage,
    getTransformTargets: () => [ctrlViewport],
    viewerZoom: 2,
    viewerGuide: 'thirds',
    onPrefsChange: (p) => ctrlPrefs.push(p),
  });
  ctrl.destroy();
  const ctrlPrefCount = ctrlPrefs.length;
  ctrl.setViewerZoom(4);
  ctrl.setViewerGuide('crosshair');
  assert.equal(ctrl.resetViewerZoom(), false);
  ctrl.syncLayout();
  assert.equal(ctrlPrefs.length, ctrlPrefCount);
  assert.equal(ctrl.viewerZoom, 2);
  assert.equal(ctrl.viewerGuide, 'thirds');
  assert.equal(totalListenerCount(winListeners), baseWin);
  assert.equal(totalListenerCount(docListeners), baseDoc);

  // 3) ComparePlayer
  const obsStartCmp = activeObservers.length;
  const cmpPrefs = [];
  const cmp = new ComparePlayer({
    srcA: '/view/a.mp4',
    srcB: '/view/b.mp4',
    viewerZoom: 2,
    viewerGuide: 'safe',
    onViewerPrefsChange: (p) => cmpPrefs.push(p),
  });
  cmp.videoA.play();
  cmp.videoB.play();
  assert.equal(cmp.videoA.paused, false);
  assert.equal(cmp.videoB.paused, false);
  assert.ok(activeObservers.length > obsStartCmp);
  assert.ok((docListeners.get('fullscreenchange') ?? []).length > baseFullscreen);

  cmp.destroy();
  for (const obs of activeObservers.slice(obsStartCmp)) {
    assert.equal(obs.disconnected, true, 'ComparePlayer ResizeObserver must disconnect on destroy');
  }
  assert.equal(totalListenerCount(winListeners), baseWin, 'ComparePlayer must leak zero window listeners');
  assert.equal(totalListenerCount(docListeners), baseDoc, 'ComparePlayer must leak zero document listeners');
  assert.equal((docListeners.get('fullscreenchange') ?? []).length, baseFullscreen);
  assert.equal(cmp.videoA.src, '');
  assert.equal(cmp.videoA.paused, true);
  assert.equal(cmp.videoB.src, '');
  assert.equal(cmp.videoB.paused, true);

  const prefCountBeforeCmp = cmpPrefs.length;
  cmp.setViewerZoom(4);
  cmp.setViewerGuide('crosshair');
  assert.equal(cmp.resetViewerZoom(), false);
  cmp.syncViewerLayout();
  assert.equal(cmpPrefs.length, prefCountBeforeCmp);
});

test('Studio._alignStageMaskPreview tracks videoStage._stage relative to studio.stage', () => {
  const studio = Object.create(Studio.prototype);
  studio.root = document.createElement('div');
  studio.stage = document.createElement('div');
  studio.screen = document.createElement('div');
  studio.stage.append(studio.screen);
  studio.stageMaskPreview = document.createElement('canvas');
  studio.stage.append(studio.stageMaskPreview);
  studio.layout = {viewerZoom: 'fit', viewerGuide: 'off'};
  studio._scheduleSaveLayout = () => {};
  studio.syncPlayhead = () => {};
  studio.syncTransport = () => {};
  studio.syncVideoLoop = () => {};
  studio.effectiveLoopPlayback = () => false;
  studio._effectivePlaybackRate = () => 1;
  studio.syncStageMaskPreview = () => {};
  studio.patchInspector = {_maskOpen: false};
  studio._stageAnnotations = {isOpen: () => false};

  studio.showVideo('/view/take1.mp4', {view: 'take', box: 'c1'});
  assert.ok(studio.videoStage);

  studio.stage.clientLeft = 2;
  studio.stage.clientTop = 1;
  mockRect(studio.stage, 800, 489, 10, 20);
  // SingleClipStage._stage is 39px shorter than studio.stage due to .h3csv-controls
  mockRect(studio.videoStage._stage, 800, 450, 12, 21);

  studio._alignStageMaskPreview(studio.activeVideo());
  assert.equal(studio.stageMaskPreview.style.left, '0px');
  assert.equal(studio.stageMaskPreview.style.top, '0px');
  assert.equal(studio.stageMaskPreview.style.right, 'auto');
  assert.equal(studio.stageMaskPreview.style.bottom, 'auto');
  assert.equal(studio.stageMaskPreview.style.width, '800px');
  assert.equal(studio.stageMaskPreview.style.height, '450px');

  // Resizing videoStage._stage updates stageMaskPreview rect
  mockRect(studio.videoStage._stage, 640, 360, 12, 21);
  studio._stageMaskLayoutDirty = true;
  studio._alignStageMaskPreview(studio.activeVideo());
  assert.equal(studio.stageMaskPreview.style.width, '640px');
  assert.equal(studio.stageMaskPreview.style.height, '360px');

  studio.setScreen();
});

test('PatchInspector.openMaskEditor aligns interactive mask canvas container to SingleClipStage._stage with matching contain-rect geometry', () => {
  const baseWin = totalListenerCount(winListeners);
  const studio = Object.create(Studio.prototype);
  studio.root = document.createElement('div');
  studio.stage = document.createElement('div');
  studio.screen = document.createElement('div');
  studio.stage.append(studio.screen);
  studio.layout = {viewerZoom: 'fit', viewerGuide: 'off'};
  studio._scheduleSaveLayout = () => {};
  studio.syncPlayhead = () => {};
  studio.syncTransport = () => {};
  studio.syncVideoLoop = () => {};
  studio.effectiveLoopPlayback = () => false;
  studio._effectivePlaybackRate = () => 1;
  studio.syncStageMaskPreview = () => {};
  studio.setForceBaseTake = () => {};
  studio._stageAnnotations = {isOpen: () => false};

  studio.showVideo('/view/take1.mp4', {view: 'take', box: 'c1'});
  const video = studio.activeVideo();
  video.videoWidth = 1280;
  video.videoHeight = 720;

  studio.stage.clientLeft = 2;
  studio.stage.clientTop = 1;
  mockRect(studio.stage, 800, 498, 10, 20);
  // SingleClipStage._stage sits above a 48px .h3csv-controls bar
  mockRect(studio.videoStage._stage, 800, 450, 12, 21);

  const patch = {
    id: 'p1',
    kind: 'ai_chunk',
    in_frame: 0,
    out_frame: 24,
    prompt: 'Fix lamp',
  };
  const box = {id: 'c1', frames: 48, exact: true, prompt: 'Test', patches: [patch]};
  const editor = {
    state: {boxes: [box], settings: {width: 1280, height: 720}},
    readOnly: false,
    host: {timelineSize: () => [1280, 720]},
    commit() {},
  };
  studio.host = {editor, timelineSize: () => [1280, 720]};

  const inspector = new PatchInspector(studio);
  inspector.target = {boxId: 'c1', patchId: 'p1'};
  inspector._resolve = () => ({editor, box, patch, readOnly: false});
  inspector.render = () => {};

  const obsBefore = activeObservers.length;
  inspector.openMaskEditor();

  assert.equal(inspector._maskOverlayEl.parentNode, studio.stage);
  const wrap = inspector._maskCanvasWrapEl;
  assert.ok(wrap);
  assert.equal(wrap.style.position, 'absolute');
  assert.equal(wrap.style.left, '0px');
  assert.equal(wrap.style.top, '0px');
  assert.equal(wrap.style.width, '800px');
  assert.equal(wrap.style.height, '450px');

  // Contain-rect inside aligned canvasWrap matches SingleClipStage._stage contain-rect exactly
  const stageContain = computeViewerContentRect(800, 450, 1280, 720);
  const wrapContain = computeViewerContentRect(
    parseFloat(wrap.style.width),
    parseFloat(wrap.style.height),
    inspector._maskCanvasEl.width,
    inspector._maskCanvasEl.height,
  );
  assert.deepEqual(wrapContain, stageContain);

  // ResizeObserver updates wrap geometry when SingleClipStage._stage resizes
  mockRect(studio.videoStage._stage, 640, 390, 12, 21);
  for (const obs of activeObservers.slice(obsBefore)) obs.trigger();
  assert.equal(wrap.style.width, '640px');
  assert.equal(wrap.style.height, '390px');

  // loadedmetadata resizes canvas and re-aligns wrap
  video.videoWidth = 720;
  video.videoHeight = 1280;
  mockRect(studio.videoStage._stage, 600, 410, 12, 21);
  video.dispatchEvent({type: 'loadedmetadata'});
  assert.equal(inspector._maskCanvasEl.width, 720);
  assert.equal(inspector._maskCanvasEl.height, 1280);
  assert.equal(wrap.style.width, '600px');
  assert.equal(wrap.style.height, '410px');

  inspector.closeMaskEditor({restoreFocus: false});
  for (const obs of activeObservers.slice(obsBefore)) {
    assert.equal(obs.disconnected, true, 'PatchInspector mask ResizeObserver must disconnect on close');
  }
  assert.equal(wrap.style.width, '');
  assert.equal(wrap.style.height, '');
  studio.setScreen();
  assert.equal(totalListenerCount(winListeners), baseWin);
});

test('Shared stage viewport CSS includes forced-colors rules and ComparePlayer Flip layout preserves grab/grabbing cursors', () => {
  ensureStageViewportStyle();
  const stageCss = document.getElementById('h3csv-style')?.textContent ?? '';
  assert.match(stageCss, /@media\s*\(forced-colors:\s*active\)/);
  assert.match(stageCss, /\.h3csp-select\s*\{[^}]*border-color:\s*ButtonBorder/i);
  assert.match(stageCss, /\.h3csp-guide-line,\s*\.h3csp-guide-rect,\s*\.h3csp-guide-rect-inner,\s*\.h3csp-guide-center\s*\{[^}]*stroke:\s*CanvasText/i);

  const cmp = new ComparePlayer({srcA: '/view/a.mp4', srcB: '/view/b.mp4'});
  const cmpCss = document.getElementById('h3ccmp-style')?.textContent ?? '';
  const flipCursorIdx = cmpCss.indexOf('.h3ccmp-root[data-layout="flip"] .h3ccmp-stage { cursor: pointer; }');
  const flipPannableIdx = cmpCss.indexOf('.h3ccmp-root[data-layout="flip"] .h3ccmp-stage.is-pannable');
  const flipPanningIdx = cmpCss.indexOf('.h3ccmp-root[data-layout="flip"] .h3ccmp-stage.is-panning');
  assert.ok(flipCursorIdx >= 0, 'flip layout base cursor rule must exist');
  assert.ok(flipPannableIdx > flipCursorIdx, 'flip layout .is-pannable cursor rule must come after base flip cursor rule');
  assert.ok(flipPanningIdx > flipCursorIdx, 'flip layout .is-panning cursor rule must come after base flip cursor rule');
  cmp.destroy();
});

test('ComparePlayer mounts viewportControls in secondaryTrack, keeps error overlays unzoomed, and ignores Retry overlay pointer/dblclick while zoomed', () => {
  const player = new ComparePlayer({
    srcA: '/view/a.mp4',
    srcB: '/view/b.mp4',
    layout: 'side-by-side',
    viewerZoom: 3,
    viewerGuide: 'thirds',
  });
  mockRect(player.stage, 800, 450);
  mockRect(player.paneA, 398, 450, 0, 0);
  mockRect(player.paneB, 398, 450, 402, 0);
  player.videoA.videoWidth = 1280;
  player.videoA.videoHeight = 720;
  player.videoB.videoWidth = 1280;
  player.videoB.videoHeight = 720;
  player.syncViewerLayout();

  // Two-row controls: viewportControls mounted in secondaryTrack alongside #742 controls
  assert.equal(player.viewportControls.parentNode, player.controlsSecondaryTrack);
  assert.equal(player.layoutGroup.parentNode, player.controlsPrimary);
  assert.equal(player.useBButton.parentNode, player.primaryActions);
  assert.equal(player.exitButton.parentNode, player.primaryActions);

  // Error overlays are siblings after viewportA/viewportB (unzoomed) and before tagA/tagB
  assert.deepEqual(player.paneA.children, [player.viewportA, player.errorOverlayA, player.tagA]);
  assert.deepEqual(player.paneB.children, [player.viewportB, player.errorOverlayB, player.tagB]);

  // Pan stage so we have non-zero panX/panY
  player.stage.dispatchEvent({type: 'pointerdown', button: 0, pointerId: 10, clientX: 200, clientY: 200, target: player.stage});
  player.stage.dispatchEvent({type: 'pointermove', pointerId: 10, clientX: 260, clientY: 240, preventDefault() {}});
  player.stage.dispatchEvent({type: 'pointerup', pointerId: 10});
  assert.equal(player.panX, 60);
  assert.equal(player.panY, 40);

  // Clicking/dragging/double-clicking Retry button or error overlay on either pane must NOT pan or reset zoom
  for (const target of [player.errorRetryA, player.errorOverlayA, player.errorRetryB, player.errorOverlayB]) {
    player.stage.capturedPointers.length = 0;
    player.stage.dispatchEvent({type: 'pointerdown', button: 0, pointerId: 11, clientX: 100, clientY: 100, target});
    assert.deepEqual(player.stage.capturedPointers, [], 'StageViewportController must ignore pointerdown on error overlay / Retry button');
    player.stage.dispatchEvent({type: 'pointermove', pointerId: 11, clientX: 180, clientY: 160, preventDefault() {}});
    player.stage.dispatchEvent({type: 'pointerup', pointerId: 11});
    assert.equal(player.panX, 60, 'error overlay interaction must not pan horizontally');
    assert.equal(player.panY, 40, 'error overlay interaction must not pan vertically');

    player.stage.dispatchEvent({type: 'dblclick', target, preventDefault() {}});
    assert.equal(player.viewerZoom, 3, 'double-clicking error overlay / Retry button must not reset zoom');
    assert.equal(player.panX, 60);
    assert.equal(player.panY, 40);
  }

  player.destroy();
});

test('SingleClipStage batches layout reads before transform writes and memoizes SVG guides across repeated wheel ticks', () => {
  const video = document.createElement('video');
  video.videoWidth = 1280;
  video.videoHeight = 720;
  const stage = new SingleClipStage(video, {viewerZoom: 'fit', viewerGuide: 'thirds'});

  let transformWritten = false;
  let totalRectReads = 0;
  let postTransformReads = 0;
  stage._viewport.style = new Proxy(stage._viewport.style, {
    set(target, prop, value) {
      if (prop === 'transform') transformWritten = true;
      target[prop] = value;
      return true;
    },
  });
  stage._stage.getBoundingClientRect = () => {
    totalRectReads += 1;
    if (transformWritten) postTransformReads += 1;
    return {left: 0, top: 0, width: 800, height: 450, right: 800, bottom: 450};
  };

  stage.syncViewerLayout();
  assert.equal(stage._guidesSvg.getAttribute('hidden'), null);
  assert.equal(stage._guidesSvg.children.length, 4);

  let svgReplaceCalls = 0;
  const origReplace = stage._guidesSvg.replaceChildren.bind(stage._guidesSvg);
  stage._guidesSvg.replaceChildren = (...nodes) => {
    svgReplaceCalls += 1;
    return origReplace(...nodes);
  };

  totalRectReads = 0;
  postTransformReads = 0;
  for (let i = 0; i < 20; i += 1) {
    transformWritten = false;
    stage._stage.dispatchEvent({type: 'wheel', deltaY: -60, deltaMode: 0, preventDefault() {}});
  }
  assert.equal(postTransformReads, 0, 'zero getBoundingClientRect calls may run after transform writes');
  assert.equal(totalRectReads, 20, 'stage bounds must be measured once per wheel tick and reused for guides');
  assert.equal(svgReplaceCalls, 0, 'active SVG guides must not rebuild across wheel ticks when layout is unchanged');
  assert.equal(stage._guidesSvg.children.length, 4);

  // Toggling guide off -> repeated syncLayout -> back on must hide, stay idle while off, and redraw on re-enable
  stage.setViewerGuide('off');
  assert.equal(stage._guidesSvg.getAttribute('hidden'), '');
  assert.equal(stage._guidesSvg.children.length, 0);
  assert.equal(svgReplaceCalls, 1, 'clearing guides once when switching to off');

  stage.syncViewerLayout();
  stage.syncViewerLayout();
  assert.equal(svgReplaceCalls, 1, 'repeated syncLayout while guides are off must not call replaceChildren');

  stage.setViewerGuide('thirds');
  assert.equal(stage._guidesSvg.getAttribute('hidden'), null);
  assert.equal(stage._guidesSvg.children.length, 4);
  assert.equal(svgReplaceCalls, 2, 'toggling guides back on must redraw SVG nodes');

  stage.destroy();
});

test('ComparePlayer batches layout reads before transform writes and memoizes both guide SVGs across repeated wheel ticks', () => {
  for (const layout of ['wipe', 'side-by-side']) {
    const player = new ComparePlayer({
      srcA: '/view/a.mp4',
      srcB: '/view/b.mp4',
      layout,
      viewerZoom: 'fit',
      viewerGuide: 'thirds',
    });
    player.videoA.videoWidth = 1280;
    player.videoA.videoHeight = 720;
    player.videoB.videoWidth = 1280;
    player.videoB.videoHeight = 720;

    let transformWritten = false;
    let postTransformReads = 0;
    let stageReads = 0;
    player.viewportA.style = new Proxy(player.viewportA.style, {
      set(target, prop, value) {
        if (prop === 'transform') transformWritten = true;
        target[prop] = value;
        return true;
      },
    });
    const wrapRect = (w, h, trackStage = false) => () => {
      if (trackStage) stageReads += 1;
      if (transformWritten) postTransformReads += 1;
      return {left: 0, top: 0, width: w, height: h, right: w, bottom: h};
    };
    player.stage.getBoundingClientRect = wrapRect(800, 450, true);
    player.paneA.getBoundingClientRect = wrapRect(layout === 'side-by-side' ? 398 : 800, 450);
    player.paneB.getBoundingClientRect = wrapRect(layout === 'side-by-side' ? 398 : 800, 450);

    player.syncViewerLayout();
    assert.equal(player.guidesSvgA.children.length, 4);
    assert.equal(player.guidesSvgB.children.length, 4);

    let svgReplaceCalls = 0;
    for (const svg of [player.guidesSvgA, player.guidesSvgB]) {
      const orig = svg.replaceChildren.bind(svg);
      svg.replaceChildren = (...nodes) => {
        svgReplaceCalls += 1;
        return orig(...nodes);
      };
    }

    postTransformReads = 0;
    stageReads = 0;
    for (let i = 0; i < 20; i += 1) {
      transformWritten = false;
      player.stage.dispatchEvent({type: 'wheel', deltaY: -60, deltaMode: 0, preventDefault() {}});
    }
    assert.equal(postTransformReads, 0, `ComparePlayer (${layout}) must make zero post-transform getBoundingClientRect calls`);
    assert.equal(svgReplaceCalls, 0, `ComparePlayer (${layout}) must make zero SVG replaceChildren calls across 20 wheel ticks`);
    if (layout === 'wipe') {
      assert.equal(stageReads, 20, 'ComparePlayer (wipe) should reuse stage bounds across pan and both guide targets');
    }

    // Resizing panes must invalidate memoized keys and redraw both guide SVGs
    player.stage.getBoundingClientRect = wrapRect(640, 360, true);
    player.paneA.getBoundingClientRect = wrapRect(layout === 'side-by-side' ? 318 : 640, 360);
    player.paneB.getBoundingClientRect = wrapRect(layout === 'side-by-side' ? 318 : 640, 360);
    player.syncViewerLayout();
    assert.equal(svgReplaceCalls, 2, `ComparePlayer (${layout}) must redraw both guide SVGs after resize`);

    player.destroy();
  }
});

test('StageViewportController caches pan bounds during drags, deduplicates bubbled window pointer events, and refreshes cache on mid-drag resize', () => {
  const video = document.createElement('video');
  video.videoWidth = 1280;
  video.videoHeight = 720;
  const stage = new SingleClipStage(video, {viewerZoom: 2});
  const ctrl = stage._viewportController;

  let rectW = 800;
  let rectH = 450;
  let rectReads = 0;
  stage._stage.getBoundingClientRect = () => {
    rectReads += 1;
    return {left: 0, top: 0, width: rectW, height: rectH, right: rectW, bottom: rectH};
  };
  stage.syncViewerLayout();

  let moveInvocations = 0;
  let upInvocations = 0;
  const origMove = ctrl._onStagePointerMove.bind(ctrl);
  const origUp = ctrl._onStagePointerUp.bind(ctrl);
  ctrl._onStagePointerMove = (event) => {
    moveInvocations += 1;
    return origMove(event);
  };
  ctrl._onStagePointerUp = (event) => {
    upInvocations += 1;
    return origUp(event);
  };

  // Start drag from a child element (video)
  rectReads = 0;
  stage._stage.dispatchEvent({type: 'pointerdown', button: 0, pointerId: 21, clientX: 200, clientY: 200, target: video});
  assert.equal(rectReads, 1, 'pointerdown measures pan bounds once');

  // Dispatch 20 child-targeted pointermove events that bubble to window
  rectReads = 0;
  for (let i = 1; i <= 20; i += 1) {
    const moveEvent = {
      type: 'pointermove',
      pointerId: 21,
      clientX: 200 + i * 5,
      clientY: 200 + i * 2,
      target: video,
      preventDefault() {},
    };
    stage._stage.dispatchEvent(moveEvent);
    window.dispatchEvent(moveEvent);
  }
  assert.equal(rectReads, 0, 'pan pointermove must perform zero getBoundingClientRect calls');
  assert.equal(moveInvocations, 20, 'bubbled child pointermove must execute _onStagePointerMove once per event');
  assert.equal(stage.panX, 100);
  assert.equal(stage.panY, 40);

  // Mid-drag ResizeObserver triggers syncLayout -> refreshes cached pan bounds for tighter clamping
  rectW = 400;
  rectH = 225;
  activeObservers.at(-1).trigger();
  rectReads = 0;
  const resizeMoveEvent = {
    type: 'pointermove',
    pointerId: 21,
    clientX: 800,
    clientY: 800,
    target: video,
    preventDefault() {},
  };
  stage._stage.dispatchEvent(resizeMoveEvent);
  window.dispatchEvent(resizeMoveEvent);
  assert.equal(rectReads, 0, 'post-resize pan move still uses refreshed cached bounds');
  assert.equal(moveInvocations, 21);
  // At 2x zoom on 400x225 stage with 16:9 video, maxX = (400*2 - 400)/2 = 200, maxY = (225*2 - 225)/2 = 112.5
  assert.equal(stage.panX, 200, 'mid-drag syncLayout must refresh cached horizontal pan clamp');
  assert.equal(stage.panY, 112.5, 'mid-drag syncLayout must refresh cached vertical pan clamp');

  // Bubbled child pointerup runs once
  const upEvent = {type: 'pointerup', pointerId: 21, target: video};
  stage._stage.dispatchEvent(upEvent);
  window.dispatchEvent(upEvent);
  assert.equal(upInvocations, 1, 'bubbled child pointerup must execute _onStagePointerUp once');
  assert.equal(ctrl.isPanDragging, false);
  assert.equal(ctrl._panBoundsCache, null, 'cancelPanDrag must clear cached pan bounds');

  // Off-stage window-only pointermove and pointerup still work when stage never receives the event
  stage._stage.dispatchEvent({type: 'pointerdown', button: 0, pointerId: 22, clientX: 100, clientY: 100, target: video});
  rectReads = 0;
  window.dispatchEvent({type: 'pointermove', pointerId: 22, clientX: 140, clientY: 120, target: document.head, preventDefault() {}});
  assert.equal(rectReads, 0);
  assert.equal(moveInvocations, 22);
  window.dispatchEvent({type: 'pointerup', pointerId: 22, target: document.head});
  assert.equal(upInvocations, 2);
  assert.equal(ctrl.isPanDragging, false);

  stage.destroy();
});

test('SingleClipStage memoizes social crop SVG guides when cropX is unchanged and rebuilds when cropX changes', () => {
  const video = document.createElement('video');
  video.videoWidth = 1280;
  video.videoHeight = 720;
  let activeCropX = 0;
  const stage = new SingleClipStage(video, {
    viewerZoom: 'fit',
    viewerGuide: '9:16',
    getActiveCropX: () => activeCropX,
  });
  mockRect(stage._stage, 800, 450);

  stage.syncViewerLayout();
  const findCropRect = () => stage._guidesSvg.children.find(
    (el) => el.getAttribute('class') === 'h3csp-guide-crop',
  );
  assert.ok(findCropRect(), 'initial 9:16 crop rect must be rendered');
  assert.equal(findCropRect().getAttribute('data-crop-x'), '0');

  let svgReplaceCalls = 0;
  const origReplace = stage._guidesSvg.replaceChildren.bind(stage._guidesSvg);
  stage._guidesSvg.replaceChildren = (...nodes) => {
    svgReplaceCalls += 1;
    return origReplace(...nodes);
  };

  // Repeated syncViewerLayout and wheel ticks with unchanged cropX must not rebuild SVG nodes
  stage.syncViewerLayout();
  stage._stage.dispatchEvent({type: 'wheel', deltaY: -60, deltaMode: 0, preventDefault() {}});
  assert.equal(svgReplaceCalls, 0, 'social crop SVG guides must stay memoized when layout and cropX are unchanged');

  // Changing cropX must bust the memo key and update the rendered crop rect
  activeCropX = 0.5;
  stage.syncViewerLayout();
  assert.equal(svgReplaceCalls, 1, 'changing cropX must invalidate the social crop guide memo key');
  assert.equal(findCropRect().getAttribute('data-crop-x'), '0.5');

  // Repeating with the new cropX stays memoized
  stage.syncViewerLayout();
  assert.equal(svgReplaceCalls, 1, 'subsequent syncLayout with unchanged cropX=0.5 must stay memoized');

  stage.destroy();
});


