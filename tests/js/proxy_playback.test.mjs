import test from 'node:test';
import assert from 'node:assert/strict';
import { installDom, findAll } from '../web/fake_dom.mjs';

installDom();

// Enhance FakeElement with media element properties, select/option support, and localStorage.
const baseCreateElement = document.createElement;
const fakeStorage = new Map();
globalThis.localStorage = {
  getItem: (k) => (fakeStorage.has(k) ? fakeStorage.get(k) : null),
  setItem: (k, v) => { fakeStorage.set(k, String(v)); },
  removeItem: (k) => { fakeStorage.delete(k); },
  clear: () => { fakeStorage.clear(); },
};
globalThis.matchMedia = () => ({
  matches: false,
  addEventListener() {},
  removeEventListener() {},
});
globalThis.MutationObserver = class {
  observe() {}
  disconnect() {}
};
globalThis.ResizeObserver = class {
  observe() {}
  disconnect() {}
};
globalThis.window = globalThis;
globalThis.innerWidth = 1280;
globalThis.innerHeight = 800;
globalThis.window.addEventListener ??= () => {};
globalThis.window.removeEventListener ??= () => {};
document.addEventListener ??= () => {};
document.removeEventListener ??= () => {};

document.createElement = (tag) => {
  const node = baseCreateElement(tag);
  node.style.setProperty ??= (k, v) => { node.style[k] = String(v); };
  node.style.removeProperty ??= (k) => { delete node.style[k]; };
  node.matches = (selector) => {
    if (selector.startsWith('.')) return node.classList.contains(selector.slice(1));
    return node.tagName === selector.toUpperCase();
  };
  node.querySelectorAll = (selector) => findAll(node, (n) => n !== node && n.matches?.(selector));
  node.querySelector = (selector) => node.querySelectorAll(selector)[0] ?? null;

  if (tag === 'video' || tag === 'audio') {
    node.paused = true;
    node.ended = false;
    node.muted = false;
    node.volume = 1;
    node.playbackRate = 1;
    node.currentTime = 0;
    node.readyState = 0;
    node.videoWidth = 640;
    node.videoHeight = 360;
    node.playCalls = 0;
    node.pauseCalls = 0;
    node.loadCalls = 0;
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
    node.load = () => {
      node.loadCalls += 1;
    };
  }
  return node;
};

const {
  PLAYBACK_RESOLUTIONS,
  normalizePlaybackResolution,
  buildSequencePlaylist,
  SequencePlayer,
} = await import('../../web/h3c_sequence_player.mjs');
const { Studio } = await import('../../web/h3c_studio.mjs');

function makeTimelineAndStatus() {
  const state = {
    version: 1,
    boxes: [
      { id: 'clip1', frames: 48 },
      { id: 'clip2', frames: 48 },
    ],
    audio_clips: [
      {
        id: 'aud1',
        slot: 'A1',
        in_full_video: true,
        start_frame: 0,
        frames: 96,
        file: { filename: 'music.wav', subfolder: 'h3_sequences/my_seq', type: 'output', v: 'aud1' },
      },
    ],
  };
  const status = {
    ok: true,
    boxes: [
      {
        id: 'clip1',
        status: 'done',
        video: {
          file: { filename: 'seg_0001.mp4', subfolder: 'h3_sequences/my_seq', type: 'output', v: '2026-01-01T00:00:01Z' },
          frames: 48,
          fps: 24,
          width: 1280,
          height: 720,
        },
      },
      {
        id: 'clip2',
        status: 'done',
        video: {
          file: { filename: 'seg_0002.mp4', subfolder: 'h3_sequences/my_seq', type: 'output', v: '2026-01-01T00:00:02Z' },
          frames: 48,
          fps: 24,
          width: 1280,
          height: 720,
        },
      },
    ],
    audio_clips: [
      {
        id: 'aud1',
        slot: 'A1',
        file: { filename: 'music.wav', subfolder: 'h3_sequences/my_seq', type: 'output', v: 'aud1' },
        duration: 4.0,
      },
    ],
  };
  return { state, status };
}

test('normalizePlaybackResolution normalizes full/half/quarter and defaults unknown values to full', () => {
  assert.deepEqual([...PLAYBACK_RESOLUTIONS], ['full', 'half', 'quarter']);
  assert.equal(normalizePlaybackResolution('full'), 'full');
  assert.equal(normalizePlaybackResolution('HALF'), 'half');
  assert.equal(normalizePlaybackResolution(' quarter '), 'quarter');
  assert.equal(normalizePlaybackResolution('eighth'), 'full');
  assert.equal(normalizePlaybackResolution(null), 'full');
});

test('SequencePlayer renders Full/Half/Quarter selector and preserves playhead, region, and playing state on URL reload', () => {
  const { state, status } = makeTimelineAndStatus();
  const fullUrl = (f) => `/view?filename=${f.filename}&subfolder=${f.subfolder}&v=${f.v}`;
  const halfUrl = (f) => (f.filename.endsWith('.mp4')
    ? `/h3c/timeline/proxy?subfolder=${f.subfolder}&filename=${f.filename}&scale=half&v=${f.v}`
    : fullUrl(f));

  const fullPlaylist = buildSequencePlaylist(state, status, fullUrl, { fullViewUrl: fullUrl });
  const halfPlaylist = buildSequencePlaylist(state, status, halfUrl, { fullViewUrl: fullUrl });

  assert.equal(fullPlaylist.segments[0].url, fullUrl(status.boxes[0].video.file));
  assert.equal(halfPlaylist.segments[0].url, halfUrl(status.boxes[0].video.file));
  assert.equal(halfPlaylist.segments[0].fullUrl, fullUrl(status.boxes[0].video.file));
  assert.notEqual(fullPlaylist.key, halfPlaylist.key);

  const changes = [];
  const player = new SequencePlayer(fullPlaylist, {
    playbackResolution: 'full',
    onPlaybackResolutionChange: (res) => changes.push(res),
  });

  const select = player.root.querySelector('.h3csp-resolution');
  assert.ok(select, 'Resolution selector should be mounted in SequencePlayer controls');
  assert.equal(select.getAttribute('aria-label'), 'Playback resolution');
  assert.equal(select.children.length, 3);
  assert.deepEqual(select.children.map((o) => [o.value, o.textContent]), [
    ['full', 'Full'],
    ['half', 'Half'],
    ['quarter', 'Quarter'],
  ]);
  assert.equal(select.value, 'full');
  assert.equal(select.classList.contains('is-proxy'), false);

  // Move playhead, activate a playback region, and start playing
  player.playRegion({ start: 0.5, end: 3.5, loop: true });
  player.seek(2.5);
  assert.equal(player.paused, false);
  assert.ok(Math.abs(player.currentTime - 2.5) < 1e-4);

  // User switches selector to Half
  select.value = 'half';
  select.dispatchEvent({ type: 'change' });
  assert.deepEqual(changes, ['half']);
  assert.equal(player.playbackResolution, 'half');
  assert.equal(select.classList.contains('is-proxy'), true);
  assert.equal(player.root.dataset.playbackResolution, 'half');

  // Reload playlist with proxy URLs: playhead, active region, and playing state must be preserved
  player.updatePlaylist(halfPlaylist);
  assert.ok(Math.abs(player.currentTime - 2.5) < 1e-4, 'Playhead time must be preserved across resolution switch');
  assert.deepEqual(player._region, { start: 0.5, end: 3.5, loop: true }, 'Active region must be preserved');
  assert.equal(player.paused, false, 'Playing state must be preserved');
  assert.ok(player._activeSlot().src.includes('/h3c/timeline/proxy?'), 'Active slot should stream proxy URL');
  assert.ok(player._activeSlot().src.includes('scale=half'));

  player.destroy();
});

test('Studio routes proxy URLs for video segments only, persists resolution, and reloads SequencePlayer in place', () => {
  fakeStorage.clear();
  const { state, status } = makeTimelineAndStatus();
  const studio = new Studio();
  let revision = 1;
  const host = {
    viewUrl: (f) => `/view?filename=${encodeURIComponent(f.filename)}&type=${f.type || 'output'}&subfolder=${encodeURIComponent(f.subfolder || '')}${f.v ? `&v=${encodeURIComponent(f.v)}` : ''}`,
    editor: {
      state,
      status,
      get editRevision() { return revision; },
    },
  };
  studio.host = host;

  // Default is Full -> /view
  assert.equal(studio.getPlaybackResolution(), 'full');
  const plFull = studio.currentSequencePlaylist();
  assert.ok(plFull.segments[0].url.startsWith('/view?'));
  assert.ok(plFull.audioTracks[0].url.startsWith('/view?'));

  // Mount SequencePlayer via showSequence and seek/play
  const player = studio.showSequence(plFull);
  player.playRegion({ start: 0.25, end: 3.75, loop: true });
  player.seek(2.25);
  assert.equal(player.paused, false);

  // Switch to Half via Studio API (or player callback)
  studio.setPlaybackResolution('half');
  assert.equal(studio.getPlaybackResolution(), 'half');
  const plHalf = studio.currentSequencePlaylist();
  assert.ok(plHalf.segments[0].url.startsWith('/h3c/timeline/proxy?'));
  assert.ok(plHalf.segments[0].url.includes('scale=half'));
  assert.ok(plHalf.segments[0].url.includes('filename=seg_0001.mp4'));
  assert.ok(plHalf.segments[0].url.includes('v=2026-01-01T00%3A00%3A01Z'));
  // Audio tracks must remain on /view, NOT /h3c/timeline/proxy
  assert.ok(plHalf.audioTracks[0].url.startsWith('/view?'));
  // Full URL is preserved on segments for frame capture
  assert.ok(plHalf.segments[0].fullUrl.startsWith('/view?'));

  // Active SequencePlayer preserved playhead, region, and playing state
  assert.ok(Math.abs(player.currentTime - 2.25) < 1e-4);
  assert.deepEqual(player._region, { start: 0.25, end: 3.75, loop: true });
  assert.equal(player.paused, false);
  assert.ok(player._activeSlot().src.startsWith('/h3c/timeline/proxy?'));

  // Persistence: a fresh Studio instance restores saved resolution from localStorage
  const studio2 = new Studio();
  assert.equal(studio2.getPlaybackResolution(), 'half');

  // Switch back to Full via SequencePlayer's control callback
  const select = player.root.querySelector('.h3csp-resolution');
  select.value = 'full';
  select.dispatchEvent({ type: 'change' });
  assert.equal(studio.getPlaybackResolution(), 'full');
  assert.ok(player._activeSlot().src.startsWith('/view?'));
  assert.ok(Math.abs(player.currentTime - 2.25) < 1e-4);

  player.destroy();
  studio.host = null;
  studio2.host = null;
});

test('Studio frame capture guard never silently saves a downscaled proxy frame to Slots', async () => {
  fakeStorage.clear();
  const studio = new Studio();
  studio.root.hidden = false;
  studio.host = {
    editor: { state: { boxes: [] }, status: { ok: true, boxes: [] } },
  };
  const proxyVideo = document.createElement('video');
  proxyVideo.src = '/h3c/timeline/proxy?subfolder=h3_sequences%2Fmy_seq&filename=seg_0001.mp4&scale=half&v=v1';
  proxyVideo.currentTime = 1.0;

  const notices = [];
  studio._announceGrabStatus = (msg, opts = {}) => notices.push({ msg: String(msg), opts });
  studio._resolveClipGrabTarget = () => null;
  studio._activeCaptureVideo = () => proxyVideo;
  studio.currentPlayheadFrame = () => 24;
  studio._captureFullSourceFramePng = async () => null;
  studio._captureVideoFramePng = async () => ({ blob: null, dataUrl: 'data:image/png;base64,AAAA' });
  studio._downloadFileUrl = () => {};

  // 1. Saving to Slots while playing a proxy when full source cannot be decoded is blocked with a clear warning
  const slotRes = await studio.grabCurrentFrame({ mode: 'slots' });
  assert.equal(slotRes, null);
  assert.ok(notices.some((n) => n.opts.error && n.msg.includes('Full') && n.msg.includes('Half proxy')));

  // 2. Downloading PNG when full source cannot be decoded clearly indicates proxy resolution
  notices.length = 0;
  const dlRes = await studio.grabCurrentFrame({ mode: 'download' });
  assert.equal(dlRes?.proxy, 'half');
  assert.ok(notices.some((n) => !n.opts.error && n.msg.includes('Half proxy')));

  // 3. When full-resolution source capture succeeds, Slots/download uses the sharp full-resolution capture
  notices.length = 0;
  studio._captureFullSourceFramePng = async (fullUrl) => {
    assert.ok(fullUrl.startsWith('/view?'));
    return { blob: null, dataUrl: 'data:image/png;base64,FULLRES' };
  };
  const fullDlRes = await studio.grabCurrentFrame({ mode: 'download' });
  assert.equal(fullDlRes?.proxy, undefined);
  assert.ok(notices.some((n) => n.msg === 'Downloaded frame f24 as PNG.'));

  studio.host = null;
});

test('SequencePlayer falls back once to fullUrl when a proxy video source errors, preserving seek and play state', () => {
  const { state, status } = makeTimelineAndStatus();
  const fullUrl = (f) => `/view?filename=${f.filename}&subfolder=${f.subfolder}&v=${f.v}`;
  const halfUrl = (f) => (f.filename.endsWith('.mp4')
    ? `/h3c/timeline/proxy?subfolder=${f.subfolder}&filename=${f.filename}&scale=half&v=${f.v}`
    : fullUrl(f));

  const halfPlaylist = buildSequencePlaylist(state, status, halfUrl, { fullViewUrl: fullUrl });
  const player = new SequencePlayer(halfPlaylist, { playbackResolution: 'half' });

  player.seek(0.75);
  player.play();
  const active = player._activeSlot();
  assert.ok(active.src.startsWith('/h3c/timeline/proxy?'));
  const playCallsBefore = active.playCalls;

  // Proxy source fails -> falls back to seg.fullUrl, preserves seek & play state
  active.dispatchEvent({ type: 'error' });
  assert.equal(active.src, halfPlaylist.segments[0].fullUrl);
  assert.ok(Math.abs(active.currentTime - 0.75) < 1e-4);
  assert.equal(active.playCalls, playCallsBefore + 1);

  // If fullUrl also errors, it does not loop or replay again
  active.dispatchEvent({ type: 'error' });
  assert.equal(active.src, halfPlaylist.segments[0].fullUrl);
  assert.equal(active.playCalls, playCallsBefore + 1);

  // Standby slot also falls back once to fullUrl when preloaded proxy errors
  active.readyState = 2;
  player._maybePreloadStandby();
  const standby = player._standbySlot();
  assert.ok(standby.src.startsWith('/h3c/timeline/proxy?'));
  standby.dispatchEvent({ type: 'error' });
  assert.equal(standby.src, halfPlaylist.segments[1].fullUrl);
  assert.equal(player._standbyMeta.url, halfPlaylist.segments[1].fullUrl);
  standby.dispatchEvent({ type: 'error' });
  assert.equal(standby.src, halfPlaylist.segments[1].fullUrl);

  // Subsequent _maybePreloadStandby() ticks must stay on fullUrl rather than reverting to the failed proxy URL
  const standbyLoadCallsBefore = standby.loadCalls;
  player._maybePreloadStandby();
  player._maybePreloadStandby();
  assert.equal(standby.src, halfPlaylist.segments[1].fullUrl);
  assert.equal(player._standbyMeta.url, halfPlaylist.segments[1].fullUrl);
  assert.equal(standby.loadCalls, standbyLoadCallsBefore);

  // Advancing to the next segment swaps cleanly to the preloaded fullUrl standby slot
  player._advanceSegment();
  assert.equal(player._activeIndex, 1);
  assert.equal(player._activeSlot(), standby);
  assert.equal(player._activeSlot().src, halfPlaylist.segments[1].fullUrl);

  // Seeking back to clip 0 keeps using its failed-proxy fullUrl fallback instead of retrying the failing proxy
  player.seek(0.25);
  assert.equal(player._activeIndex, 0);
  assert.equal(player._activeSlot().src, halfPlaylist.segments[0].fullUrl);

  // destroy() removes error listeners cleanly and clears failed proxy tracking
  player.destroy();
  assert.equal(player._failedProxyUrls.size, 0);
  active.setAttribute('src', halfPlaylist.segments[0].url);
  active.dispatchEvent({ type: 'error' });
  assert.equal(active.src, halfPlaylist.segments[0].url);
});

test('Studio._proxyViewUrl matches backend subfolder/filename rules and falls through to /view for nested takes', () => {
  fakeStorage.clear();
  const studio = new Studio();

  // Valid top-level sequence video uses /h3c/timeline/proxy
  const valid = studio._defaultViewUrl(
    { filename: 'seg_0001.mp4', subfolder: 'h3_sequences/my_seq', type: 'output', v: 'v1' },
    { resolution: 'half' },
  );
  assert.ok(valid.startsWith('/h3c/timeline/proxy?'));

  // Nested archived take subfolder falls through to /view
  const nestedTake = studio._defaultViewUrl(
    { filename: 'seg_0001.mp4', subfolder: 'h3_sequences/my_seq/takes/seg_0001_20261229-120000', type: 'output', v: 'v1' },
    { resolution: 'half' },
  );
  assert.ok(nestedTake.startsWith('/view?'));

  // Traversal or hidden/nested filenames fall through to /view
  for (const badFile of [
    { filename: '../seg_0001.mp4', subfolder: 'h3_sequences/my_seq', type: 'output' },
    { filename: 'sub/seg_0001.mp4', subfolder: 'h3_sequences/my_seq', type: 'output' },
    { filename: 'sub\\seg_0001.mp4', subfolder: 'h3_sequences/my_seq', type: 'output' },
    { filename: '.hidden.mp4', subfolder: 'h3_sequences/my_seq', type: 'output' },
    { filename: 'seg_0001.mp4', subfolder: 'h3_sequences/..', type: 'output' },
  ]) {
    assert.equal(studio._proxyViewUrl(badFile, 'half'), '');
    assert.ok(studio._defaultViewUrl(badFile, { resolution: 'half' }).startsWith('/view?'));
  }
});
