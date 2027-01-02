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

// Enhance FakeElement with canvas 2D mock, video state (including rVFC), and query helpers.
const baseCreateElement = document.createElement;
let drawImageCalls = [];
let getImageDataCalls = [];
let putImageDataCalls = [];
let fillRectCalls = [];
let nextGetImageDataProvider = null;
let rvfcIdSeq = 0;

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
      node._tainted = false;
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
        fillRect(x, y, w, h) {
          fillRectCalls.push({ canvas: node, x, y, w, h });
        },
        strokeRect() {},
        fillText() {},
        save() {},
        restore() {},
        setLineDash() {},
        createImageData(w, h) {
          return { data: new Uint8ClampedArray(w * h * 4), width: w, height: h };
        },
        putImageData(imgData, dx, dy) {
          putImageDataCalls.push({ canvas: node, imgData, dx, dy });
        },
        drawImage(src, ...args) {
          drawImageCalls.push({ canvas: node, src, args });
          node._lastSource = src;
          if (src?._taintCanvasOnDraw) {
            node._tainted = true;
          }
        },
        getImageData(sx, sy, sw, sh) {
          getImageDataCalls.push({ canvas: node, src: node._lastSource, sx, sy, sw, sh });
          if (node._tainted) {
            const err = new Error('The canvas has been tainted by cross-origin data.');
            err.name = 'SecurityError';
            throw err;
          }
          if (typeof nextGetImageDataProvider === 'function') {
            return nextGetImageDataProvider(node._lastSource, sw, sh, node);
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
      if (tag === 'video') {
        node._rvfcQueue = new Map();
        node._cancelledRvfcIds = [];
        node.requestVideoFrameCallback = (cb) => {
          const id = ++rvfcIdSeq;
          node._rvfcQueue.set(id, cb);
          return id;
        };
        node.cancelVideoFrameCallback = (id) => {
          node._cancelledRvfcIds.push(id);
          node._rvfcQueue.delete(id);
        };
      }
    }
    return node;
  };
}
installScopeTestDom();

// Deterministic rAF + rVFC + performance.now harness.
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

function resetHarness(t) {
  drawImageCalls = [];
  getImageDataCalls = [];
  putImageDataCalls = [];
  fillRectCalls = [];
  nextGetImageDataProvider = null;
  rafQueue.clear();
  cancelledRafIds.length = 0;
  fakeNowMs = 1000;
  performance.now = () => fakeNowMs;
  globalThis.localStorage = createFakeStorage();
  t?.after?.(() => {
    performance.now = realPerfNow;
  });
}

function stepRaf(deltaMs = 16) {
  fakeNowMs += deltaMs;
  const batch = [...rafQueue.entries()];
  rafQueue.clear();
  for (const [, cb] of batch) cb(fakeNowMs);
}

function stepRvfc(video, deltaMs = 16) {
  fakeNowMs += deltaMs;
  const batch = [...(video?._rvfcQueue?.entries?.() ?? [])];
  video?._rvfcQueue?.clear?.();
  for (const [, cb] of batch) cb(fakeNowMs, { mediaTime: video.currentTime });
}

const {
  SCOPE_STYLE_ID,
  SCOPE_MODES,
  SCOPE_SAMPLE_MAX_WIDTH,
  SCOPE_SAMPLE_MAX_HEIGHT,
  SCOPE_MIN_INTERVAL_MS,
  REC709_TARGETS,
  rgbToRec709YCbCr,
  computeSampleDimensions,
  computeScopeStats,
  renderWaveform,
  renderParade,
  renderVectorscope,
  ScopeWorkerClient,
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

test('renderWaveform, renderParade, and renderVectorscope use ImageData compositing and plot 100%-saturated Rec. 709 green/magenta', (t) => {
  resetHarness(t);
  const w = 8;
  const h = 4;
  // Include 100%-saturated Rec. 709 green (0,255,0) and magenta (255,0,255)
  const rgba = new Uint8ClampedArray(w * h * 4);
  for (let i = 0; i < w * h; i += 1) {
    const isGreen = i % 2 === 0;
    rgba[i * 4] = isGreen ? 0 : 255;
    rgba[i * 4 + 1] = isGreen ? 255 : 0;
    rgba[i * 4 + 2] = isGreen ? 0 : 255;
    rgba[i * 4 + 3] = 255;
  }
  const stats = computeScopeStats(rgba, w, h);
  const canvas = document.createElement('canvas');

  renderWaveform(canvas, stats);
  assert.equal(putImageDataCalls.length, 1, 'waveform composites via single putImageData');
  assert.equal(fillRectCalls.length, 0, 'waveform avoids per-bin fillRect');

  putImageDataCalls = [];
  renderParade(canvas, stats);
  assert.equal(putImageDataCalls.length, 3, 'parade composites 3 channels via putImageData');
  assert.equal(fillRectCalls.length, 0, 'parade avoids per-bin fillRect');

  putImageDataCalls = [];
  renderVectorscope(canvas, stats);
  assert.equal(putImageDataCalls.length, 1, 'vectorscope composites via single putImageData');
  assert.equal(fillRectCalls.length, 0, 'vectorscope avoids per-bin fillRect');
  // Verify non-zero alpha pixels were written for 100%-saturated green/magenta (~0.355 radius^2 > 0.27)
  const vecData = putImageDataCalls[0].imgData.data;
  let plottedPixels = 0;
  for (let i = 3; i < vecData.length; i += 4) {
    if (vecData[i] > 0) plottedPixels += 1;
  }
  assert.ok(plottedPixels >= 2, '100%-saturated Rec. 709 green and magenta pixels are plotted without clipping');
});

test('VideoScopesDrawer performs zero captures when closed and throttles to <= 20 fps during playback', async (t) => {
  resetHarness(t);
  let playing = true;
  const fakeVideo = document.createElement('video');
  fakeVideo.paused = false;
  const drawer = new VideoScopesDrawer({
    storageNamespace: 'unit',
    getSources: () => [{ id: 'main', slot: 'a', label: 'Clip 1', video: fakeVideo }],
    isPlaying: () => playing,
  });

  assert.equal(drawer.open, false);
  assert.equal(drawer.root.hidden, true);
  await drawer.sampleNow();
  drawer.notifyPlaybackState(true);
  stepRvfc(fakeVideo, 100);
  stepRaf(100);
  assert.equal(drawImageCalls.length, 0, 'zero frame captures when drawer is closed');
  assert.equal(drawer.sampleCount, 0);

  // Opening triggers an immediate sample and starts throttled rVFC loop
  drawer.setOpen(true);
  await settle();
  assert.equal(drawer.sampleCount, 1);
  assert.equal(drawer._rvfcHandle?.video, fakeVideo);

  // Within 50ms throttle window, rVFC ticks should not capture again
  stepRvfc(fakeVideo, 16);
  stepRvfc(fakeVideo, 16);
  assert.equal(drawer.sampleCount, 1, 'throttled within 50ms interval');

  // After >= 50ms total elapsed, next rVFC tick captures
  stepRvfc(fakeVideo, SCOPE_MIN_INTERVAL_MS);
  await settle();
  assert.equal(drawer.sampleCount, 2);

  // Closing halts sampling completely
  drawer.setOpen(false);
  stepRvfc(fakeVideo, 100);
  stepRaf(100);
  assert.equal(drawer.sampleCount, 2);

  drawer.destroy();
});

test('VideoScopesDrawer catches SecurityError on tainted canvas, resets canvas, and recovers on clean video', async (t) => {
  resetHarness(t);
  const taintedVideo = document.createElement('video');
  taintedVideo._taintCanvasOnDraw = true;
  const cleanVideo = document.createElement('video');
  let sources = [
    { id: 'a', slot: 'a', label: 'Tainted A', video: taintedVideo },
    { id: 'b', slot: 'b', label: 'Clean B', video: cleanVideo },
  ];
  const drawer = new VideoScopesDrawer({
    storageNamespace: 'taint-test',
    compareMode: true,
    getSources: () => sources,
    isPlaying: () => false,
  });

  // In A+B pass, Tainted A taints and resets _sampleCanvas so Clean B still succeeds on a fresh canvas
  drawer.setOpen(true);
  await settle();
  assert.equal(drawer.noticeEl.hidden, false);
  assert.match(drawer.taintError, /cross-origin tainted/i);
  assert.match(drawer.noticeEl.textContent, /cross-origin tainted/i);
  assert.equal(drawer._latestEntries.length, 1, 'Clean B still captured after Tainted A reset canvas');
  assert.equal(drawer._latestEntries[0].id, 'b');
  assert.ok(drawer._latestEntries[0].stats, 'Clean B stats computed on fresh untainted canvas');

  // Switching solely to clean video recovers completely and clears the taint banner
  sources = [{ id: 'b', slot: 'b', label: 'Clean B', video: cleanVideo }];
  await drawer.sampleNow();
  assert.equal(drawer.noticeEl.hidden, true, 'taint notice clears when all sources are clean');
  assert.equal(drawer.taintError, '');
  assert.ok(drawer._latestEntries[0]?.stats);

  drawer.destroy();
});

test('VideoScopesDrawer coalesces rapid sampleNow() bursts and ignores stale in-flight results after clear()', async (t) => {
  resetHarness(t);
  const fakeVideo = document.createElement('video');
  const drawer = new VideoScopesDrawer({
    storageNamespace: 'coalesce-test',
    getSources: () => [{ id: 'main', slot: 'a', label: 'Clip 1', video: fakeVideo }],
    isPlaying: () => false,
  });

  drawer.setOpen(true);
  await settle();
  const initialSamples = drawer.sampleCount;

  // Burst of 4 synchronous sampleNow() calls coalesces into a single capture
  const p1 = drawer.sampleNow();
  const p2 = drawer.sampleNow();
  const p3 = drawer.sampleNow();
  const p4 = drawer.sampleNow();
  await Promise.all([p1, p2, p3, p4]);
  assert.equal(drawer.sampleCount, initialSamples + 1, 'rapid sampleNow burst coalesced to 1 capture');

  // Simulate an async worker compute in-flight when clear() is called
  let resolveSlowCompute = null;
  drawer._workerClient = {
    isBusy: false,
    compute: () => new Promise((resolve) => { resolveSlowCompute = resolve; }),
    destroy() {},
  };
  const slowPromise = drawer.sampleNow();
  await Promise.resolve();
  assert.equal(typeof resolveSlowCompute, 'function', 'slow worker compute started');

  // clear() bumps _sampleSeq so resolving the stale worker job must not repaint _latestEntries
  drawer.clear();
  resolveSlowCompute(computeScopeStats(makeSolidFrame(4, 2, 255, 255, 255), 4, 2));
  const result = await slowPromise;
  assert.equal(result, false, 'stale in-flight result discarded after clear()');
  assert.equal(drawer._latestEntries.length, 0);

  drawer.destroy();
});

test('VideoScopesDrawer attaches ResizeObserver only when open and disconnects on close and destroy', (t) => {
  resetHarness(t);
  const realRO = globalThis.ResizeObserver;
  const roInstances = [];
  globalThis.ResizeObserver = class MockResizeObserver {
    constructor(cb) {
      this.cb = cb;
      this.observed = [];
      this.disconnected = 0;
      roInstances.push(this);
    }
    observe(target) { this.observed.push(target); }
    disconnect() { this.disconnected += 1; }
  };
  t.after(() => { globalThis.ResizeObserver = realRO; });

  const drawer = new VideoScopesDrawer({ storageNamespace: 'ro-test' });
  assert.equal(roInstances.length, 0, 'no ResizeObserver while closed');

  drawer.setOpen(true);
  assert.equal(roInstances.length, 1);
  assert.equal(roInstances[0].observed.length, 1);
  assert.equal(roInstances[0].disconnected, 0);

  drawer.setOpen(false);
  assert.equal(roInstances[0].disconnected, 1, 'ResizeObserver disconnected on close');

  drawer.setOpen(true);
  assert.equal(roInstances.length, 2, 'ResizeObserver recreated on re-open');
  drawer.destroy();
  assert.equal(roInstances[1].disconnected, 1, 'ResizeObserver disconnected on destroy');
});

test('ScopeWorkerClient handles worker error and postMessage failure with synchronous fallback', async (t) => {
  resetHarness(t);
  const realWorker = globalThis.Worker;
  const realCreateObjectURL = URL.createObjectURL;
  const realRevokeObjectURL = URL.revokeObjectURL;
  const revokedUrls = [];
  const createdWorkers = [];
  let throwOnPostMessage = false;

  URL.createObjectURL = () => 'blob:mock-scope-worker';
  URL.revokeObjectURL = (u) => { revokedUrls.push(u); };
  globalThis.Worker = class MockWorker {
    constructor(url) {
      this.url = url;
      this.terminated = false;
      this.onmessage = null;
      this.onerror = null;
      createdWorkers.push(this);
    }
    postMessage(msg) {
      if (throwOnPostMessage) throw new Error('DataCloneError');
      this.lastMsg = msg;
    }
    terminate() {
      this.terminated = true;
    }
  };
  t.after(() => {
    globalThis.Worker = realWorker;
    URL.createObjectURL = realCreateObjectURL;
    URL.revokeObjectURL = realRevokeObjectURL;
  });

  // Case 1: worker.onerror tears down worker, resolves pending with null, and subsequent compute uses sync fallback
  const client1 = new ScopeWorkerClient();
  const rgba = makeSolidFrame(4, 2, 200, 100, 50);
  const pending = client1.compute(rgba, 4, 2);
  assert.equal(client1.usingWorker, true);
  assert.equal(createdWorkers.length, 1);
  createdWorkers[0].onerror(new Error('worker crashed'));
  assert.equal(await pending, null);
  assert.equal(client1.usingWorker, false);
  assert.equal(createdWorkers[0].terminated, true);
  assert.deepEqual(revokedUrls, ['blob:mock-scope-worker']);

  const fallbackStats = await client1.compute(makeSolidFrame(4, 2, 255, 255, 255), 4, 2);
  assert.equal(fallbackStats.clipHighPct, 100, 'subsequent call falls back synchronously');
  client1.destroy();

  // Case 2: postMessage throws -> immediate sync fallback and teardown
  throwOnPostMessage = true;
  const client2 = new ScopeWorkerClient();
  const syncStats = await client2.compute(makeSolidFrame(4, 2, 0, 0, 0), 4, 2);
  assert.equal(syncStats.clipLowPct, 100, 'postMessage error immediately falls back synchronously');
  assert.equal(client2.usingWorker, false);
  client2.destroy();
});

test('VideoScopesDrawer persists visibility, mode, and trace brightness in localStorage', (t) => {
  resetHarness(t);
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
});

// ============================================================================
// Part C: SequencePlayer integration
// ============================================================================

test('SequencePlayer toggles Scopes drawer with stable aria-label, keeps 2-video budget, and cleans up on destroy', async (t) => {
  resetHarness(t);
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
  assert.equal(scopesBtn.getAttribute('aria-label'), 'Video scopes');
  assert.equal(player.scopesOpen, false);

  // Closed: seeking does not capture any frames
  player.seek(0.5);
  await settle();
  assert.equal(drawImageCalls.length, 0);

  // Open via button click
  scopesBtn.click();
  await settle();
  assert.equal(player.scopesOpen, true);
  assert.equal(scopesBtn.getAttribute('aria-pressed'), 'true');
  assert.equal(scopesBtn.getAttribute('aria-label'), 'Video scopes', 'accessible name stays stable when pressed');
  assert.equal(player.scopesDrawer.root.hidden, false);
  assert.ok(player.scopesDrawer.sampleCount >= 1);

  // Seeking while open triggers an immediate sample
  const beforeSeek = player.scopesDrawer.sampleCount;
  player.seek(1.0);
  await settle();
  assert.equal(player.scopesDrawer.sampleCount, beforeSeek + 1);

  // Destroy cleans up drawer cleanly
  const drawerRef = player.scopesDrawer;
  player.destroy();
  assert.equal(player.scopesDrawer, null);
  assert.equal(drawerRef._destroyed, true);
  assert.equal(drawerRef._sampleCanvas, null);
});

test('SequencePlayer rebinds rVFC across multi-clip swap, updates single-source title, and falls back to rAF on reverse playback', async (t) => {
  resetHarness(t);
  const state = {
    version: 1,
    boxes: [
      { id: 'b1', frames: 48 },
      { id: 'b2', frames: 48 },
      { id: 'b3', frames: 48, reverse: true },
    ],
  };
  const status = {
    boxes: [
      { id: 'b1', status: 'done', video: { file: { filename: 'clip1.mp4', subfolder: 'seq', type: 'output' }, frames: 48, fps: 24, width: 640, height: 360 } },
      { id: 'b2', status: 'done', video: { file: { filename: 'clip2.mp4', subfolder: 'seq', type: 'output' }, frames: 48, fps: 24, width: 640, height: 360 } },
      { id: 'b3', status: 'done', video: { file: { filename: 'clip3.mp4', subfolder: 'seq', type: 'output' }, frames: 48, fps: 24, width: 640, height: 360 } },
    ],
  };
  const playlist = buildSequencePlaylist(state, status, (f) => `/view/${f.filename}`);
  const player = new SequencePlayer(playlist, { width: 640, height: 360 });
  player.setScopesOpen(true);
  await settle();

  const slot0 = player._activeSlot();
  const titleEl = () => player.scopesDrawer.body.querySelector('.h3csc-pane-title');
  assert.match(titleEl().textContent, /Clip 1\/3/);

  // Start playback on Clip 1 -> rVFC bound to slot 0
  await player.play();
  assert.equal(player.scopesDrawer._rvfcHandle?.video, slot0);

  // Advance to Clip 2 (preloaded into standby -> _swapToStandby)
  player._advanceSegment();
  await settle();
  const slot1 = player._activeSlot();
  assert.notEqual(slot1, slot0, 'active slot swapped to standby');
  assert.equal(player.scopesDrawer._rvfcHandle?.video, slot1, 'rVFC rebound to new active slot');
  assert.ok(slot0._cancelledRvfcIds.length >= 1, 'old slot rVFC was cancelled');
  assert.match(titleEl().textContent, /Clip 2\/3/, 'single-source pane title updated to Clip 2/3');

  // Firing rVFC on slot1 continues sampling Clip 2
  const beforeSlot1Tick = player.scopesDrawer.sampleCount;
  stepRvfc(slot1, SCOPE_MIN_INTERVAL_MS + 10);
  await settle();
  assert.equal(player.scopesDrawer.sampleCount, beforeSlot1Tick + 1, 'scopes continue updating on Clip 2');

  // Advance to reverse Clip 3 (active.paused === true) -> falls back to rAF loop
  player._advanceSegment();
  await settle();
  assert.equal(player._activeSlot().paused, true, 'reverse segment keeps active video paused');
  assert.equal(player.scopesDrawer._rvfcHandle, null, 'rVFC not parked on paused reverse video');
  assert.notEqual(player.scopesDrawer._rafId, null, 'falls back to rAF during reverse playback');
  assert.match(titleEl().textContent, /Clip 3\/3/, 'single-source pane title updated to Clip 3/3');

  player.destroy();
});

// ============================================================================
// Part D: ComparePlayer integration (A+B, Swap, Flip, Lead-in pre-roll)
// ============================================================================

const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

test('ComparePlayer Scopes drawer syncs with A+B source selector, toggleSwap, Flip layout, and Lead-in pre-roll', async (t) => {
  resetHarness(t);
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
  assert.equal(player.scopesButton.getAttribute('aria-label'), 'Video scopes');
  assert.equal(drawImageCalls.length, 0);

  // Open scopes in paired A + B mode
  player.scopesButton.click();
  await settle();
  assert.equal(player.scopesOpen, true);
  assert.equal(player.scopesButton.getAttribute('aria-pressed'), 'true');
  assert.equal(player.scopesButton.getAttribute('aria-label'), 'Video scopes');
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

  // Flip layout focuses the active flip side and updates single-source title
  player.setLayout('flip');
  await settle();
  assert.equal(player.scopesDrawer._latestEntries.length, 1);
  assert.equal(player.scopesDrawer._latestEntries[0].id, 'a');
  assert.match(player.scopesDrawer.body.querySelector('.h3csc-pane-title').textContent, /A · Take 1/);
  player.flipAB();
  await settle();
  assert.equal(player.scopesDrawer._latestEntries[0].id, 'b');
  assert.match(player.scopesDrawer.body.querySelector('.h3csc-pane-title').textContent, /B · Take 2/);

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
});

test('ComparePlayer rebinds rVFC across _enterTakePhaseFromLeadIn(), refreshes on setLeadInConfig(), and stops loop on pause/ended/emptied', async (t) => {
  resetHarness(t);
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
      label: 'Pre-roll Clip 1',
    },
    leadInEnabled: true,
  });

  player.setScopesOpen(true);
  player.seekVirtual(0.2);
  await player.play();
  await settle();

  assert.equal(player.inLeadInPhase, true);
  assert.equal(player.scopesDrawer._rvfcHandle?.video, player.leadVideoA, 'rVFC bound to leadVideoA during lead-in');

  // Crossing into Take phase during playback rebinds rVFC from leadVideoA to videoA and samples immediately
  const beforeCutSamples = player.scopesDrawer.sampleCount;
  player._enterTakePhaseFromLeadIn({ forcePlay: true });
  await settle();
  assert.equal(player.inLeadInPhase, false);
  assert.equal(player.scopesDrawer._rvfcHandle?.video, player.videoA, 'rVFC rebound to videoA after lead-in cut');
  assert.ok(player.leadVideoA._cancelledRvfcIds.length >= 1, 'old leadVideoA rVFC was cancelled');
  assert.ok(player.scopesDrawer.sampleCount > beforeCutSamples, 'take phase sampled immediately on cut');

  // Firing rVFC on videoA continues sampling
  const afterCutSamples = player.scopesDrawer.sampleCount;
  stepRvfc(player.videoA, SCOPE_MIN_INTERVAL_MS + 10);
  await settle();
  assert.ok(player.scopesDrawer.sampleCount > afterCutSamples, 'videoA rVFC continues sampling');

  // toggleSwap during playback rebinds rVFC to videoB
  player.toggleSwap();
  assert.equal(player.scopesDrawer._rvfcHandle?.video, player.videoB, 'toggleSwap rebinds rVFC to videoB');

  // Native pause/ended/emptied events on videoA stop the scope loop
  player.videoA.paused = true;
  player.videoA.dispatchEvent(new Event('pause'));
  assert.equal(player.scopesDrawer._rvfcHandle, null, 'onPauseA stops rVFC loop');
  assert.equal(player.scopesDrawer._rafId, null, 'onPauseA stops rAF loop');

  await player.play();
  assert.notEqual(player.scopesDrawer._rvfcHandle, null);
  player.videoA.paused = true;
  player.videoA.dispatchEvent(new Event('ended'));
  assert.equal(player.scopesDrawer._rvfcHandle, null, 'onEndedA stops rVFC loop');

  await player.play();
  assert.notEqual(player.scopesDrawer._rvfcHandle, null);
  player.videoA.paused = true;
  player.videoA.dispatchEvent(new Event('emptied'));
  assert.equal(player.scopesDrawer._rvfcHandle, null, 'onEmptiedA stops rVFC loop');

  // Clearing lead-in via setLeadInConfig() while in lead-in phase refreshes scopes to Take A/B
  player.seekVirtual(0.2);
  await settle();
  assert.equal(player.inLeadInPhase, true);
  assert.ok(player.scopesDrawer._latestEntries.some((e) => e.id === 'lead-a'));
  player.setLeadInConfig({ available: false });
  await settle();
  assert.equal(player.inLeadInPhase, false);
  assert.ok(player.scopesDrawer._latestEntries.some((e) => e.id === 'a'), 'setLeadInConfig refreshed scopes to Take A');

  player.destroy();
});

test('VideoScopesDrawer stylesheet wraps mode and source tabs within narrow viewports while preserving coarse-pointer targets', (t) => {
  resetHarness(t);
  const drawer = new VideoScopesDrawer({ storageNamespace: 'css-wrap-test', compareMode: true });
  const styleEl = document.getElementById(SCOPE_STYLE_ID);
  assert.ok(styleEl, 'scope stylesheet injected into document.head');
  const css = styleEl.textContent;

  const headerGroupsRule = /\.h3csc-header-left,\s*\.h3csc-header-right\s*\{[^}]*\}/.exec(css)?.[0] ?? '';
  assert.match(headerGroupsRule, /flex-wrap:\s*wrap/i, 'header left/right groups allow wrapping');
  assert.match(headerGroupsRule, /max-width:\s*100%/i, 'header left/right groups constrain max-width to 100%');

  const tabContainersRule = /\.h3csc-tabs,\s*\.h3csc-sources\s*\{[^}]*\}/.exec(css)?.[0] ?? '';
  assert.match(tabContainersRule, /flex-wrap:\s*wrap/i, '.h3csc-tabs and .h3csc-sources wrap onto multiple rows when narrow');
  assert.match(tabContainersRule, /max-width:\s*100%/i, '.h3csc-tabs and .h3csc-sources constrain max-width to 100%');

  const coarseIdx = css.indexOf('@media (pointer: coarse)');
  const narrowIdx = css.indexOf('@media (max-width: 600px)');
  assert.ok(coarseIdx >= 0, 'coarse-pointer media query present');
  assert.ok(narrowIdx > coarseIdx, 'max-width: 600px media query follows pointer: coarse to override horizontal padding');

  const coarseBlock = css.slice(coarseIdx, narrowIdx);
  assert.match(coarseBlock, /min-height:\s*36px/i, 'coarse-pointer keeps 36px touch-friendly tab height');

  const forcedIdx = css.indexOf('@media (forced-colors: active)');
  const narrowBlock = css.slice(narrowIdx, forcedIdx > narrowIdx ? forcedIdx : css.length);
  assert.match(narrowBlock, /\.h3csc-header\s*\{[^}]*padding:\s*4px\s+8px[^}]*gap:\s*6px/i, 'narrow viewport tightens header padding and gap');
  assert.match(narrowBlock, /\.h3csc-tab,\s*\.h3csc-source-btn\s*\{[^}]*padding:\s*4px\s+8px/i, 'narrow viewport tightens horizontal tab padding to 4px 8px');

  drawer.destroy();
});
