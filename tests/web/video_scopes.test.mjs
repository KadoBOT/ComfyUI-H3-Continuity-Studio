import test from 'node:test';
import assert from 'node:assert/strict';
import { installDom, findAll } from './fake_dom.mjs';

installDom();

// In-memory localStorage mock for deterministic persistence tests.
function createFakeStorage() {
  const store = new Map();
  return {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => { store.set(String(k), String(v)); },
    removeItem: (k) => { store.delete(k); },
    clear: () => { store.clear(); },
    _store: store,
  };
}

// Enhance FakeElement with canvas 2D mock, video state, and query helpers.
const baseCreateElement = document.createElement;
let drawImageCalls = [];
let getImageDataCalls = [];
let nextGetImageDataProvider = null;

function installScopeTestDom() {
  document.createElement = (tag) => {
    const node = baseCreateElement(tag);
    node.matches = (selector) => {
      if (selector === 'video') return node.tagName === 'VIDEO';
      if (selector === 'audio') return node.tagName === 'AUDIO';
      if (selector === 'canvas') return node.tagName === 'CANVAS';
      if (selector.startsWith('.')) return node.classList.contains(selector.slice(1));
      return node.tagName === selector.toUpperCase();
    };
    node.querySelectorAll = (selector) => findAll(node, (n) => n !== node && n.matches?.(selector));
    node.querySelector = (selector) => node.querySelectorAll(selector)[0] ?? null;

    if (tag === 'canvas') {
      node.width = 0;
      node.height = 0;
      node.getBoundingClientRect = () => ({ width: 320, height: 180 });
      const ctx = {
        fillStyle: '',
        strokeStyle: '',
        lineWidth: 1,
        font: '',
        textAlign: '',
        textBaseline: '',
        setTransform() {},
        clearRect() {},
        beginPath() {},
        moveTo() {},
        lineTo() {},
        closePath() {},
        arc() {},
        stroke() {},
        fill() {},
        fillRect() {},
        strokeRect() {},
        fillText() {},
        save() {},
        restore() {},
        setLineDash() {},
        drawImage(src, dx, dy, dw, dh) {
          drawImageCalls.push({ src, dx, dy, dw, dh });
          node._lastSource = src;
        },
        getImageData(sx, sy, sw, sh) {
          getImageDataCalls.push({ src: node._lastSource, sx, sy, sw, sh });
          if (typeof nextGetImageDataProvider === 'function') {
            return nextGetImageDataProvider(node._lastSource, sw, sh);
          }
          const data = new Uint8ClampedArray(sw * sh * 4);
          for (let i = 0; i < sw * sh; i += 1) {
            data[i * 4] = 128;
            data[i * 4 + 1] = 128;
            data[i * 4 + 2] = 128;
            data[i * 4 + 3] = 255;
          }
          return { data, width: sw, height: sh };
        },
      };
      node.getContext = () => ctx;
    }

    if (tag === 'video' || tag === 'audio') {
      node.paused = true;
      node.ended = false;
      node.muted = false;
      node.volume = 1;
      node.playbackRate = 1;
      node.currentTime = 0;
      node.duration = 4.0;
      node.readyState = 4;
      node.videoWidth = 640;
      node.videoHeight = 360;
      node.playsInline = false;
      node.controls = false;
      node.preload = '';
      Object.defineProperty(node, 'src', {
        configurable: true,
        get() { return this.getAttribute('src') ?? ''; },
        set(val) { this.setAttribute('src', val); },
      });
      node.play = () => {
        node.paused = false;
        node.ended = false;
        return Promise.resolve();
      };
      node.pause = () => {
        node.paused = true;
      };
      node.load = () => {};
    }
    return node;
  };
}
installScopeTestDom();

// Deterministic rAF + performance.now harness.
let rafIdSeq = 0;
const rafQueue = new Map();
const cancelledRafIds = [];
let fakeNowMs = 1000;
const realPerfNow = performance.now.bind(performance);

globalThis.requestAnimationFrame = (cb) => {
  const id = ++rafIdSeq;
  rafQueue.set(id, cb);
  return id;
};
globalThis.cancelAnimationFrame = (id) => {
  cancelledRafIds.push(id);
  rafQueue.delete(id);
};

function resetHarness() {
  drawImageCalls = [];
  getImageDataCalls = [];
  nextGetImageDataProvider = null;
  rafQueue.clear();
  cancelledRafIds.length = 0;
  fakeNowMs = 1000;
  performance.now = () => fakeNowMs;
  globalThis.localStorage = createFakeStorage();
}

function stepRaf(deltaMs = 16) {
  fakeNowMs += deltaMs;
  const batch = [...rafQueue.entries()];
  rafQueue.clear();
  for (const [, cb] of batch) cb(fakeNowMs);
}

const {
  SCOPE_MODES,
  SCOPE_SAMPLE_MAX_WIDTH,
  SCOPE_SAMPLE_MAX_HEIGHT,
  SCOPE_MIN_INTERVAL_MS,
  REC709_TARGETS,
  rgbToRec709YCbCr,
  computeSampleDimensions,
  computeScopeStats,
  VideoScopesDrawer,
} = await import('../../web/h3c_video_scopes.mjs');
const { SequencePlayer, buildSequencePlaylist } = await import('../../web/h3c_sequence_player.mjs');
const { ComparePlayer } = await import('../../web/h3c_compare_player.mjs');

function makeSolidFrame(width, height, r, g, b) {
  const data = new Uint8ClampedArray(width * height * 4);
  for (let i = 0; i < width * height; i += 1) {
    data[i * 4] = r;
    data[i * 4 + 1] = g;
    data[i * 4 + 2] = b;
    data[i * 4 + 3] = 255;
  }
  return data;
}

// ============================================================================
// Part A: Rec. 709 pixel math & clipping counters
// ============================================================================

test('rgbToRec709YCbCr matches ITU-R BT.709 coefficients for black, white, gray, and primaries', () => {
  const black = rgbToRec709YCbCr(0, 0, 0);
  assert.equal(black.y, 0);
  assert.equal(black.cb, 0);
  assert.equal(black.cr, 0);

  const white = rgbToRec709YCbCr(255, 255, 255);
  assert.ok(Math.abs(white.y - 1) < 1e-6);
  assert.ok(Math.abs(white.cb) < 1e-6);
  assert.ok(Math.abs(white.cr) < 1e-6);

  const red = rgbToRec709YCbCr(255, 0, 0);
  assert.ok(Math.abs(red.y - 0.2126) < 1e-6);
  assert.ok(Math.abs(red.cr - 0.5) < 1e-4);
  assert.ok(red.cb < 0);

  const green = rgbToRec709YCbCr(0, 255, 0);
  assert.ok(Math.abs(green.y - 0.7152) < 1e-6);
  assert.ok(green.cb < 0 && green.cr < 0);

  const blue = rgbToRec709YCbCr(0, 0, 255);
  assert.ok(Math.abs(blue.y - 0.0722) < 1e-6);
  assert.ok(Math.abs(blue.cb - 0.5) < 1e-4);
  assert.ok(blue.cr < 0);

  assert.equal(REC709_TARGETS.length, 6);
  assert.deepEqual(REC709_TARGETS.map((t) => t.label), ['R', 'Mg', 'B', 'Cy', 'G', 'Yl']);
});

test('computeSampleDimensions bounds frames to 256x144 while preserving aspect ratio', () => {
  assert.deepEqual(computeSampleDimensions(1920, 1080), {
    width: SCOPE_SAMPLE_MAX_WIDTH,
    height: SCOPE_SAMPLE_MAX_HEIGHT,
  });
  assert.deepEqual(computeSampleDimensions(720, 1280), { width: 81, height: 144 });
  assert.deepEqual(computeSampleDimensions(128, 72), { width: 128, height: 72 });
  assert.deepEqual(computeSampleDimensions(0, 720), { width: 0, height: 0 });
});

test('computeScopeStats accurately accumulates waveform, parade, histogram, vectorscope, and clipping counters', () => {
  // 4x2 frame: 2 white pixels (clip hi), 2 black pixels (clip lo), 4 mid-gray pixels (neutral)
  const w = 4;
  const h = 2;
  const rgba = new Uint8ClampedArray(w * h * 4);
  const pixels = [
    [255, 255, 255], [255, 255, 255], [0, 0, 0], [0, 0, 0],
    [128, 128, 128], [128, 128, 128], [128, 128, 128], [128, 128, 128],
  ];
  pixels.forEach(([r, g, b], i) => {
    rgba[i * 4] = r;
    rgba[i * 4 + 1] = g;
    rgba[i * 4 + 2] = b;
    rgba[i * 4 + 3] = 255;
  });

  const stats = computeScopeStats(rgba, w, h);
  assert.equal(stats.pixelCount, 8);
  assert.equal(stats.clipHighCount, 2);
  assert.equal(stats.clipLowCount, 2);
  assert.equal(stats.clipHighPct, 25);
  assert.equal(stats.clipLowPct, 25);
  assert.equal(stats.histLuma[255], 2);
  assert.equal(stats.histLuma[0], 2);
  assert.equal(stats.histLuma[128], 4);
  assert.equal(stats.histR[255], 2);
  assert.equal(stats.histG[0], 2);
  assert.equal(stats.histB[128], 4);
  // Column 0 has white at row 0 and gray at row 1
  assert.equal(stats.waveform[0 * 256 + 255], 1);
  assert.equal(stats.waveform[0 * 256 + 128], 1);
  // All pixels are achromatic so vectorscope center holds all 8 pixels
  const center = Math.round(0.5 * (stats.vectorSize - 1));
  assert.equal(stats.vector[center * stats.vectorSize + center], 8);
});

// ============================================================================
// Part B: VideoScopesDrawer throttling, taint handling, persistence, cleanup
// ============================================================================

test('VideoScopesDrawer performs zero captures when closed and throttles to <= 20 fps during playback', async () => {
  resetHarness();
  let playing = true;
  const fakeVideo = document.createElement('video');
  const drawer = new VideoScopesDrawer({
    storageNamespace: 'unit',
    getSources: () => [{ id: 'main', slot: 'a', label: 'Clip 1', video: fakeVideo }],
    isPlaying: () => playing,
  });

  assert.equal(drawer.open, false);
  assert.equal(drawer.root.hidden, true);
  await drawer.sampleNow();
  drawer.notifyPlaybackState(true);
  stepRaf(100);
  assert.equal(drawImageCalls.length, 0, 'zero frame captures when drawer is closed');
  assert.equal(drawer.sampleCount, 0);

  // Opening triggers an immediate sample and starts throttled rAF loop
  drawer.setOpen(true);
  await Promise.resolve();
  assert.equal(drawer.sampleCount, 1);

  // Within 50ms throttle window, rAF ticks should not capture again
  stepRaf(16);
  stepRaf(16);
  assert.equal(drawer.sampleCount, 1, 'throttled within 50ms interval');

  // After >= 50ms total elapsed, next rAF tick captures
  stepRaf(SCOPE_MIN_INTERVAL_MS);
  await Promise.resolve();
  assert.equal(drawer.sampleCount, 2);

  // Closing halts sampling completely
  drawer.setOpen(false);
  stepRaf(100);
  assert.equal(drawer.sampleCount, 2);

  drawer.destroy();
  performance.now = realPerfNow;
});

test('VideoScopesDrawer catches SecurityError on tainted canvas and shows inline notice without throwing', async () => {
  resetHarness();
  const fakeVideo = document.createElement('video');
  nextGetImageDataProvider = () => {
    const err = new Error('The canvas has been tainted by cross-origin data.');
    err.name = 'SecurityError';
    throw err;
  };
  const drawer = new VideoScopesDrawer({
    storageNamespace: 'taint-test',
    getSources: () => [{ id: 'main', slot: 'a', label: 'Clip 1', video: fakeVideo }],
    isPlaying: () => false,
  });

  drawer.setOpen(true);
  await Promise.resolve();
  assert.equal(drawer.noticeEl.hidden, false);
  assert.match(drawer.taintError, /cross-origin tainted/i);
  assert.match(drawer.noticeEl.textContent, /cross-origin tainted/i);

  drawer.destroy();
  performance.now = realPerfNow;
});

test('VideoScopesDrawer persists visibility, mode, and trace brightness in localStorage', () => {
  resetHarness();
  const drawer1 = new VideoScopesDrawer({ storageNamespace: 'persist' });
  drawer1.setOpen(true);
  drawer1.setMode('quad');
  drawer1.setTrace(1.4);
  drawer1.destroy();

  const drawer2 = new VideoScopesDrawer({ storageNamespace: 'persist' });
  assert.equal(drawer2.open, true);
  assert.equal(drawer2.mode, 'quad');
  assert.equal(drawer2.trace, 1.4);
  assert.equal(drawer2.body.dataset.layout, 'quad');
  assert.equal(drawer2.body.querySelectorAll('canvas').length, 4);

  // All 5 mode tabs exist with proper ARIA tab semantics
  assert.equal(drawer2.modeButtons.size, SCOPE_MODES.length);
  assert.equal(drawer2.modeButtons.get('quad').getAttribute('aria-selected'), 'true');
  assert.equal(drawer2.modeButtons.get('waveform').getAttribute('aria-selected'), 'false');

  drawer2.destroy();
  performance.now = realPerfNow;
});

// ============================================================================
// Part C: SequencePlayer integration
// ============================================================================

test('SequencePlayer toggles Scopes drawer with aria-pressed, keeps 2-video budget, and cleans up on destroy', async () => {
  resetHarness();
  const state = {
    version: 1,
    boxes: [{ id: 'b1', frames: 48 }],
  };
  const status = {
    boxes: [{
      id: 'b1',
      status: 'done',
      video: { file: { filename: 'clip1.mp4', subfolder: 'seq', type: 'output' }, frames: 48, fps: 24, width: 640, height: 360 },
    }],
  };
  const playlist = buildSequencePlaylist(state, status, (f) => `/view/${f.filename}`);
  const player = new SequencePlayer(playlist, { width: 640, height: 360 });

  // Strictly 2 <video> elements in SequencePlayer root
  assert.equal(player.root.querySelectorAll('video').length, 2);

  const scopesBtn = player.root.querySelector('.h3csp-scopes');
  assert.ok(scopesBtn, 'Scopes toggle button mounted in SequencePlayer control bar');
  assert.equal(scopesBtn.getAttribute('aria-pressed'), 'false');
  assert.equal(player.scopesOpen, false);

  // Closed: seeking does not capture any frames
  player.seek(0.5);
  await Promise.resolve();
  assert.equal(drawImageCalls.length, 0);

  // Open via button click
  scopesBtn.click();
  await Promise.resolve();
  assert.equal(player.scopesOpen, true);
  assert.equal(scopesBtn.getAttribute('aria-pressed'), 'true');
  assert.equal(player.scopesDrawer.root.hidden, false);
  assert.ok(player.scopesDrawer.sampleCount >= 1);

  // Seeking while open triggers an immediate sample
  const beforeSeek = player.scopesDrawer.sampleCount;
  player.seek(1.0);
  await Promise.resolve();
  assert.equal(player.scopesDrawer.sampleCount, beforeSeek + 1);

  // Destroy cleans up drawer cleanly
  const drawerRef = player.scopesDrawer;
  player.destroy();
  assert.equal(player.scopesDrawer, null);
  assert.equal(drawerRef._destroyed, true);
  assert.equal(drawerRef._sampleCanvas, null);
  performance.now = realPerfNow;
});

// ============================================================================
// Part D: ComparePlayer integration (A+B, Swap, Flip, Lead-in pre-roll)
// ============================================================================

const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

test('ComparePlayer Scopes drawer syncs with A+B source selector, toggleSwap, Flip layout, and Lead-in pre-roll', async () => {
  resetHarness();
  nextGetImageDataProvider = (src, sw, sh) => {
    // Distinguish Take A (bright white), Take B (dark black), Lead-in (mid gray)
    if (src?.dataset?.compareLeadSlot) return { data: makeSolidFrame(sw, sh, 128, 128, 128), width: sw, height: sh };
    if (src?.dataset?.compareSlot === 'a') return { data: makeSolidFrame(sw, sh, 255, 255, 255), width: sw, height: sh };
    return { data: makeSolidFrame(sw, sh, 0, 0, 0), width: sw, height: sh };
  };

  const player = new ComparePlayer({
    srcA: '/view/takeA.mp4',
    srcB: '/view/takeB.mp4',
    labelA: 'A · Take 1',
    labelB: 'B · Take 2',
    layout: 'wipe',
    leadIn: {
      available: true,
      clipNumber: 1,
      url: '/view/prev.mp4',
      startSec: 2.0,
      endSec: 3.0,
      durationSec: 1.0,
      fps: 24,
      speed: 1,
      reverse: false,
      takeEntryFrame: 0,
      label: 'Pre-roll Clip 1 (1.0s)',
    },
    leadInEnabled: false,
  });

  assert.equal(player.scopesButton.getAttribute('aria-pressed'), 'false');
  assert.equal(drawImageCalls.length, 0);

  // Open scopes in paired A + B mode
  player.scopesButton.click();
  await settle();
  assert.equal(player.scopesOpen, true);
  assert.equal(player.scopesButton.getAttribute('aria-pressed'), 'true');
  assert.equal(player.scopesDrawer.body.dataset.layout, 'compare');
  assert.equal(player.scopesDrawer._latestEntries.length, 2);
  assert.equal(player.scopesDrawer._latestEntries[0].id, 'a');
  assert.equal(player.scopesDrawer._latestEntries[1].id, 'b');
  assert.equal(player.scopesDrawer._latestEntries[0].stats.clipHighPct, 100);
  assert.equal(player.scopesDrawer._latestEntries[1].stats.clipLowPct, 100);

  // Swap A/B reorders the paired scope columns to match left/right panes
  player.toggleSwap();
  await settle();
  assert.equal(player.scopesDrawer._latestEntries[0].id, 'b');
  assert.equal(player.scopesDrawer._latestEntries[1].id, 'a');

  // Flip layout focuses the active flip side
  player.setLayout('flip');
  await settle();
  assert.equal(player.scopesDrawer._latestEntries.length, 1);
  assert.equal(player.scopesDrawer._latestEntries[0].id, 'a');
  player.flipAB();
  await settle();
  assert.equal(player.scopesDrawer._latestEntries[0].id, 'b');

  // Source selector explicitly picks Take A
  player.setLayout('side-by-side');
  player.scopesDrawer.setCompareSource('a');
  await settle();
  assert.equal(player.scopesDrawer._latestEntries.length, 1);
  assert.equal(player.scopesDrawer._latestEntries[0].id, 'a');

  // Lead-in pre-roll samples leadVideoA when seekVirtual enters pre-roll phase
  player.scopesDrawer.setCompareSource('both');
  player.setLeadIn(true);
  player.seekVirtual(0.25);
  await settle();
  assert.equal(player.inLeadInPhase, true);
  assert.ok(player.scopesDrawer._latestEntries.some((e) => e.id === 'lead-a'));
  assert.equal(player.scopesDrawer._latestEntries[0].stats.clipHighPct, 0);
  assert.equal(player.scopesDrawer._latestEntries[0].stats.clipLowPct, 0);

  // Crossing the cut via seekVirtual transitions back to Take A / Take B
  player.seekVirtual(1.5);
  await settle();
  assert.equal(player.inLeadInPhase, false);
  assert.ok(player.scopesDrawer._latestEntries.some((e) => e.id === 'a'));

  const drawerRef = player.scopesDrawer;
  player.destroy();
  assert.equal(player.scopesDrawer, null);
  assert.equal(drawerRef._destroyed, true);
  performance.now = realPerfNow;
});
