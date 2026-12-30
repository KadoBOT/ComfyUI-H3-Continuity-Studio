import test from 'node:test';
import assert from 'node:assert/strict';

import { findAll, installDom } from './fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';

function setupDom() {
  installDom();
  const body = document.createElement('body');
  const docEl = document.createElement('html');
  document.body = body;
  document.documentElement = docEl;

  const baseCreate = document.createElement;
  document.createElement = (tag) => {
    const node = baseCreate(tag);
    node.matches = (selector) => {
      const t = node.tagName?.toLowerCase() ?? '';
      return selector.split(',').some((raw) => {
        const s = raw.trim();
        if (!s) return false;
        if (s === 'video:not(.h3cx-live)') return t === 'video' && !node.classList.contains('h3cx-live');
        if (s.startsWith('.')) return node.classList.contains(s.slice(1));
        return t === s.toLowerCase();
      });
    };
    node.querySelectorAll = (sel) => findAll(node, (n) => n !== node && n.matches?.(sel));
    node.querySelector = (sel) => node.querySelectorAll(sel)[0] ?? null;
    if (tag === 'video' || tag === 'audio') {
      node.paused = true;
      node.ended = false;
      node.muted = false;
      node.volume = 1;
      node.playbackRate = 1;
      node.defaultPlaybackRate = 1;
      node.preservesPitch = true;
      node.mozPreservesPitch = true;
      node.webkitPreservesPitch = true;
      node.currentTime = 0;
      node.readyState = 1;
      node.duration = 4;
      node.seeking = false;
      node.loop = false;
      Object.defineProperty(node, 'src', {
        configurable: true,
        get() { return this.getAttribute('src') ?? ''; },
        set(val) { this.setAttribute('src', val); },
      });
      node.play = () => {
        node.paused = false;
        node.ended = false;
        node.dispatchEvent({ type: 'play', target: node });
        return Promise.resolve();
      };
      node.pause = () => {
        node.paused = true;
        node.dispatchEvent({ type: 'pause', target: node });
      };
      node.load = () => {};
    }
    return node;
  };
}

setupDom();

const { buildSequencePlaylist, SequencePlayer } = await import('../../web/h3c_sequence_player.mjs');
const { Studio } = await import('../../web/h3c_studio.mjs');
const { ExpandedTimeline } = await import('../../web/h3c_expanded_timeline.mjs');

const viewUrl = (file) => `/view/${file?.filename ?? file}`;

test('SequencePlayer sets preservesPitch=false on active and standby for audio_pitch_preserve=false and restores true on subsequent clips', () => {
  const realRaf = globalThis.requestAnimationFrame;
  const realCancel = globalThis.cancelAnimationFrame;
  const queue = new Map();
  let seq = 0;
  globalThis.requestAnimationFrame = (cb) => { const id = ++seq; queue.set(id, cb); return id; };
  globalThis.cancelAnimationFrame = (id) => { queue.delete(id); };

  try {
    const state = model.parseState(JSON.stringify({
      version: 1,
      requires: ['clip-edits-1'],
      boxes: [
        { id: 'b1', frames: 48, exact: true, speed: 2, audio_pitch_preserve: false, prompt: 'Varispeed' },
        { id: 'b2', frames: 48, exact: true, cut: true, speed: 1, prompt: 'Normal' },
        { id: 'b3', frames: 48, exact: true, cut: true, speed: 0.5, audio_pitch_preserve: false, prompt: 'Slow varispeed' },
      ],
    }));
    const status = {
      boxes: [
        { id: 'b1', status: 'done', has_video: true, frames: 48, video: { filename: 'c1.mp4', type: 'output' } },
        { id: 'b2', status: 'done', has_video: true, frames: 48, video: { filename: 'c2.mp4', type: 'output' } },
        { id: 'b3', status: 'done', has_video: true, frames: 48, video: { filename: 'c3.mp4', type: 'output' } },
      ],
    };
    const playlist = buildSequencePlaylist(state, status, viewUrl);
    assert.equal(playlist.segments[0].audioPitchPreserve, false);
    assert.equal(playlist.segments[1].audioPitchPreserve, undefined);
    assert.equal(playlist.segments[2].audioPitchPreserve, false);

    const player = new SequencePlayer(playlist);
    // Active is seg 0 (audioPitchPreserve: false), standby preloaded for seg 1 (true)
    const active0 = player._activeSlot();
    assert.equal(active0.preservesPitch, false);
    assert.equal(active0.mozPreservesPitch, false);
    assert.equal(active0.webkitPreservesPitch, false);

    // Seek into seg 1 (normal clip, restores true) with seg 2 (audioPitchPreserve: false) near end so standby preloads seg 2
    player.seek(playlist.segments[1].outputStartSec + 0.5);
    player._maybePreloadStandby();
    player._applyAudioSettings();
    const active1 = player._activeSlot();
    const standby1 = player._standbySlot();
    assert.equal(active1.preservesPitch, true);
    assert.equal(active1.mozPreservesPitch, true);
    assert.equal(active1.webkitPreservesPitch, true);
    assert.equal(standby1.preservesPitch, false);
    assert.equal(standby1.mozPreservesPitch, false);
    assert.equal(standby1.webkitPreservesPitch, false);

    // Toggling audio_pitch_preserve on active clip updates preservesPitch immediately via updatePlaylist
    state.boxes[0].audio_pitch_preserve = true;
    const nextPlaylist = buildSequencePlaylist(state, status, viewUrl);
    player.seek(0.1);
    assert.equal(player._activeSlot().preservesPitch, false);
    player.updatePlaylist(nextPlaylist);
    assert.equal(player._activeSlot().preservesPitch, true);

    player.destroy();
  } finally {
    globalThis.requestAnimationFrame = realRaf;
    globalThis.cancelAnimationFrame = realCancel;
  }
});

test('Studio._resolveClipGrabTarget resolves retimed 2x and reversed clip frames via shared retime mapper', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'b1', frames: 72, exact: true, trim_in: 12, trim_out: 60, speed: 2, prompt: 'Fast 2x' },
      { id: 'b2', frames: 72, exact: true, cut: true, trim_in: 10, trim_out: 50, reverse: true, prompt: 'Reversed' },
    ],
  }));
  const vis0 = model.visibleFrames(state, 0); // (60 - 12) / 2 = 24
  let playhead = 10;
  const fakeStudio = Object.create(Studio.prototype);
  fakeStudio.view = 'take';
  fakeStudio.host = {
    editor: {
      state,
      selected: 0,
      playheadFrame: playhead,
      isClipRendered: () => true,
      statusOf: () => ({ status: 'done', video: { filename: 'c.mp4' } }),
    },
  };
  fakeStudio.isTimelineExpanded = () => true;
  fakeStudio._isSequenceMounted = () => false;
  fakeStudio.activePlayer = () => null;
  fakeStudio.currentPlayheadFrame = () => playhead;

  // Unstacked 2x clip at timeline offset 10 -> trimIn + 20 = 12 + 20 = 32
  const fastTarget = fakeStudio._resolveClipGrabTarget();
  assert.equal(fastTarget.boxIndex, 0);
  assert.equal(fastTarget.frame, 32);

  // Reversed clip at offset 0 (global frame = vis0 = 24) -> trimOut - 1 = 50 - 1 = 49
  playhead = vis0;
  const revTarget = fakeStudio._resolveClipGrabTarget();
  assert.equal(revTarget.boxIndex, 1);
  assert.equal(revTarget.frame, 49);
});

test('Classic Take view showVideo, timelineFrameOf, and seekTimeline stay synced with retimed/reversed clips and combined speed', () => {
  const realRaf = globalThis.requestAnimationFrame;
  const realCancel = globalThis.cancelAnimationFrame;
  const realPerfNow = performance.now.bind(performance);
  let now = 2000;
  let seq = 0;
  const queue = new Map();
  globalThis.requestAnimationFrame = (cb) => { const id = ++seq; queue.set(id, cb); return id; };
  globalThis.cancelAnimationFrame = (id) => { queue.delete(id); };
  performance.now = () => now;
  const stepRaf = (ms) => {
    now += ms;
    const batch = [...queue.entries()];
    queue.clear();
    for (const [, cb] of batch) cb(now);
  };

  try {
    const state = model.parseState(JSON.stringify({
      version: 1,
      requires: ['clip-edits-1'],
      boxes: [
        { id: 'b1', frames: 72, exact: true, trim_in: 12, trim_out: 60, speed: 2, audio_pitch_preserve: false, prompt: 'Fast 2x' },
        { id: 'b2', frames: 48, exact: true, cut: true, trim_in: 0, trim_out: 48, speed: 1, reverse: true, prompt: 'Reversed' },
      ],
    }));
    let playhead = 0;
    const fakeStudio = Object.create(Studio.prototype);
    fakeStudio.screen = document.createElement('div');
    fakeStudio.playbackRate = 2;
    fakeStudio.shuttleSpeed = 0;
    fakeStudio.view = 'take';
    fakeStudio.host = {
      editor: {
        state,
        selected: 0,
        playheadFrame: 0,
        setPlayhead(f) { playhead = f; this.playheadFrame = f; },
        fullLink: { hidden: true },
        status: {},
      },
    };
    fakeStudio.syncVideoLoop = () => {};
    fakeStudio.syncTransport = () => {};
    fakeStudio.syncStageMaskPreview = () => {};
    fakeStudio.isTimelineExpanded = () => false;
    fakeStudio.activePlayer = () => {
      const child = fakeStudio.screen.firstElementChild;
      return child?.tagName === 'VIDEO' ? { kind: 'video', video: child } : null;
    };

    // 1. Unstacked 2x clip with transport 2x -> combined 4x, preservesPitch=false
    fakeStudio.showVideo('/view/c1.mp4', { view: 'take', box: 'b1', stacked: '' });
    const v1 = fakeStudio.screen.firstElementChild;
    assert.equal(v1.playbackRate, 4);
    assert.equal(v1.preservesPitch, false);

    // Seeking to timeline frame 10 -> (12 + 20) / 24 = 32 / 24
    fakeStudio.seekTimeline(10);
    assert.ok(Math.abs(v1.currentTime - 32 / 24) < 1e-6);
    assert.ok(Math.abs(fakeStudio.timelineFrameOf(v1) - 10) < 1e-6);

    // Stacked clip does NOT double-apply speed or pitch override
    fakeStudio.showVideo('/view/c1_stack.mp4', { view: 'take', box: 'b1', stacked: '1' });
    const v1Stack = fakeStudio.screen.firstElementChild;
    assert.equal(v1Stack.playbackRate, 2);
    assert.equal(v1Stack.preservesPitch, true);
    fakeStudio.seekTimeline(10);
    assert.ok(Math.abs(v1Stack.currentTime - 10 / 24) < 1e-6);
    assert.ok(Math.abs(fakeStudio.timelineFrameOf(v1Stack) - 10) < 1e-6);

    // 2. Reversed unstacked clip steps backward via rAF stepper and keeps playhead synced
    fakeStudio.playbackRate = 1;
    fakeStudio.showVideo('/view/c2.mp4', { view: 'take', box: 'b2', stacked: '' });
    const v2 = fakeStudio.screen.firstElementChild;
    assert.ok(v2._h3cReverseStepper);
    v2.play();
    assert.equal(v2._h3cReverseStepper.isRunning(), true);
    assert.equal(v2.currentTime, 2.0); // trimOut=48 -> 2.0s
    assert.ok(Math.abs(playhead - 24) < 1e-6); // start of b2 is 24

    stepRaf(500); // 0.5s backward -> 1.5s -> 12 frames into b2 -> playhead 36
    assert.ok(Math.abs(v2.currentTime - 1.5) < 1e-6);
    assert.ok(Math.abs(playhead - 36) < 1e-6);

    fakeStudio.setScreen();
    assert.equal(v2._h3cReverseStepper.isRunning(), false);
  } finally {
    globalThis.requestAnimationFrame = realRaf;
    globalThis.cancelAnimationFrame = realCancel;
    performance.now = realPerfNow;
  }
});

test('ExpandedTimeline._playClip prefers status.stack.file, applies clipSpeed & preservesPitch, and steps backward on reversed unstacked clips', () => {
  const realRaf = globalThis.requestAnimationFrame;
  const realCancel = globalThis.cancelAnimationFrame;
  const realPerfNow = performance.now.bind(performance);
  let now = 3000;
  let seq = 0;
  const queue = new Map();
  globalThis.requestAnimationFrame = (cb) => { const id = ++seq; queue.set(id, cb); return id; };
  globalThis.cancelAnimationFrame = (id) => { queue.delete(id); };
  performance.now = () => now;
  const stepRaf = (ms) => {
    now += ms;
    const batch = [...queue.entries()];
    queue.clear();
    for (const [, cb] of batch) cb(now);
  };

  try {
    const state = model.parseState(JSON.stringify({
      version: 1,
      requires: ['clip-edits-1'],
      boxes: [
        { id: 'b1', frames: 72, exact: true, trim_in: 12, trim_out: 60, speed: 2, audio_pitch_preserve: false, prompt: 'Stacked 2x' },
        { id: 'b2', frames: 72, exact: true, cut: true, trim_in: 12, trim_out: 60, speed: 2, audio_pitch_preserve: false, prompt: 'Unstacked 2x' },
        { id: 'b3', frames: 48, exact: true, cut: true, trim_in: 0, trim_out: 48, speed: 1, reverse: true, prompt: 'Unstacked rev' },
      ],
    }));
    const statuses = {
      b1: { video: { file: { filename: 'b1_raw.mp4' } }, stack: { file: { filename: 'b1_stack.mp4' } } },
      b2: { video: { file: { filename: 'b2_raw.mp4' } } },
      b3: { video: { file: { filename: 'b3_raw.mp4' } } },
    };
    let playhead = 0;
    const et = Object.create(ExpandedTimeline.prototype);
    et.root = document.createElement('div');
    et.playbackRate = 1;
    et._playheadFrame = 0;
    et._videoNodes = new Map();
    et._bridgeNodes = new Map();
    et._previewTake = null;
    et.editor = {
      state,
      selected: 0,
      select(i) { this.selected = i; },
      setPlayhead(f) { playhead = f; et._playheadFrame = f; },
      statusOf: (box) => statuses[box.id],
      host: { viewUrl },
      onPlayheadChange() {},
    };
    et._pauseComposerPreviewVideo = () => false;
    et._setPlayIcon = () => {};

    // 1. Stacked clip prefers status.stack.file and does NOT double-apply speed or pitch override
    const thumb1 = document.createElement('div');
    et._playClip({ box: state.boxes[0], index: 0, baseStartFrame: 0, baseEndFrame: 24, startFrame: 0, endFrame: 24 }, null, thumb1);
    assert.equal(et._inlineVideoEl.src, '/view/b1_stack.mp4');
    assert.equal(et._inlineVideoEl.playbackRate, 1);
    assert.equal(et._inlineVideoEl.preservesPitch, true);
    et._inlineVideoEl.currentTime = 0.5; // 12 frames into stacked file
    et._inlineVideoEl.dispatchEvent({ type: 'timeupdate', target: et._inlineVideoEl });
    assert.equal(playhead, 12);

    // 2. Unstacked 2x clip applies clipSpeed(box) and preservesPitch=false, and maps timeupdate via speed
    const thumb2 = document.createElement('div');
    et._playClip({ box: state.boxes[1], index: 1, baseStartFrame: 24, baseEndFrame: 48, startFrame: 24, endFrame: 48 }, null, thumb2);
    assert.equal(et._inlineVideoEl.src, '/view/b2_raw.mp4');
    assert.equal(et._inlineVideoEl.playbackRate, 2);
    assert.equal(et._inlineVideoEl.preservesPitch, false);
    et._inlineVideoEl.currentTime = 32 / 24; // trimIn=12 + 20 source frames at 2x = 10 timeline frames -> 24 + 10 = 34
    et._inlineVideoEl.dispatchEvent({ type: 'timeupdate', target: et._inlineVideoEl });
    assert.equal(playhead, 34);

    // 3. Reversed unstacked clip steps backward via rAF stepper and keeps playhead synchronized
    const thumb3 = document.createElement('div');
    et._playClip({ box: state.boxes[2], index: 2, baseStartFrame: 48, baseEndFrame: 96, startFrame: 48, endFrame: 96 }, null, thumb3);
    assert.equal(et._inlineVideoEl.src, '/view/b3_raw.mp4');
    assert.ok(et._inlineReverseStepper?.isRunning());
    assert.equal(et._inlineVideoEl.currentTime, 2.0);
    assert.equal(playhead, 48);

    stepRaf(500); // 0.5s backward -> 1.5s -> 12 timeline frames -> 48 + 12 = 60
    assert.ok(Math.abs(et._inlineVideoEl.currentTime - 1.5) < 1e-6);
    assert.equal(playhead, 60);

    et._stopInlineVideo();
    assert.equal(et._inlineReverseStepper, null);
  } finally {
    globalThis.requestAnimationFrame = realRaf;
    globalThis.cancelAnimationFrame = realCancel;
    performance.now = realPerfNow;
  }
});

test('Async pause dispatch on native Play does not kill _h3cReverseStepper, and mid-playback reverse toggle transitions cleanly', async () => {
  const realRaf = globalThis.requestAnimationFrame;
  const realCancel = globalThis.cancelAnimationFrame;
  const realPerfNow = performance.now.bind(performance);
  let now = 4000;
  let seq = 0;
  const queue = new Map();
  globalThis.requestAnimationFrame = (cb) => { const id = ++seq; queue.set(id, cb); return id; };
  globalThis.cancelAnimationFrame = (id) => { queue.delete(id); };
  performance.now = () => now;
  const stepRaf = (ms) => {
    now += ms;
    const batch = [...queue.entries()];
    queue.clear();
    for (const [, cb] of batch) cb(now);
  };

  try {
    const state = model.parseState(JSON.stringify({
      version: 1,
      requires: ['clip-edits-1'],
      boxes: [
        { id: 'b1', frames: 48, exact: true, trim_in: 0, trim_out: 48, speed: 1, reverse: true, prompt: 'Reversed' },
      ],
    }));
    const fakeStudio = Object.create(Studio.prototype);
    fakeStudio.screen = document.createElement('div');
    fakeStudio.playbackRate = 1;
    fakeStudio.shuttleSpeed = 0;
    fakeStudio.view = 'take';
    fakeStudio.host = {
      editor: {
        state,
        selected: 0,
        playheadFrame: 0,
        setPlayhead(f) { this.playheadFrame = f; },
        fullLink: { hidden: true },
        status: {},
      },
    };
    fakeStudio.syncVideoLoop = () => {};
    fakeStudio.syncTransport = () => {};
    fakeStudio.syncStageMaskPreview = () => {};
    fakeStudio.isTimelineExpanded = () => false;
    fakeStudio.activePlayer = () => {
      const child = fakeStudio.screen.firstElementChild;
      return child?.tagName === 'VIDEO' ? { kind: 'video', video: child } : null;
    };

    fakeStudio.showVideo('/view/rev.mp4', { view: 'take', box: 'b1', stacked: '' });
    const v = fakeStudio.screen.firstElementChild;
    // Simulate real browser async pause event dispatch
    v.pause = () => {
      v.paused = true;
      queueMicrotask(() => v.dispatchEvent({ type: 'pause', target: v }));
    };

    v.play();
    assert.equal(v._h3cReverseStepper.isRunning(), true);
    await Promise.resolve(); // flush async pause microtask
    assert.equal(v._h3cReverseStepper.isRunning(), true, 'stepper must survive async pause fired by start()');
    stepRaf(250);
    assert.ok(Math.abs(v.currentTime - 1.75) < 1e-6);

    // Subsequent genuine pause stops the stepper
    v.dispatchEvent({ type: 'pause', target: v });
    assert.equal(v._h3cReverseStepper.isRunning(), false);

    // Mid-playback reverse toggle transitions active forward playback into reverse stepper
    state.boxes[0].reverse = false;
    fakeStudio.showVideo('/view/rev.mp4', { view: 'take', box: 'b1', stacked: '' });
    assert.equal(v._h3cReverseStepper, null);
    v.currentTime = 1.25;
    v.play();
    assert.equal(v.paused, false);
    state.boxes[0].reverse = true;
    fakeStudio.showVideo('/view/rev.mp4', { view: 'take', box: 'b1', stacked: '' });
    assert.ok(v._h3cReverseStepper?.isRunning(), 'toggling reverse on mid-playback should start reverse stepper');
    await Promise.resolve();
    assert.equal(v._h3cReverseStepper.isRunning(), true);
    stepRaf(250);
    assert.ok(Math.abs(v.currentTime - 1.0) < 1e-6);

    fakeStudio.setScreen();
  } finally {
    globalThis.requestAnimationFrame = realRaf;
    globalThis.cancelAnimationFrame = realCancel;
    performance.now = realPerfNow;
  }
});

test('Reversed Take view playRegion range loop, timeline expand, reverse shuttle, transport state, stepFrames, and chosen bridge/patch guard', () => {
  const realRaf = globalThis.requestAnimationFrame;
  const realCancel = globalThis.cancelAnimationFrame;
  const realPerfNow = performance.now.bind(performance);
  let now = 6000;
  let seq = 0;
  const queue = new Map();
  globalThis.requestAnimationFrame = (cb) => { const id = ++seq; queue.set(id, cb); return id; };
  globalThis.cancelAnimationFrame = (id) => { queue.delete(id); };
  performance.now = () => now;
  const stepRaf = (ms) => {
    now += ms;
    const batch = [...queue.entries()];
    queue.clear();
    for (const [, cb] of batch) cb(now);
  };

  try {
    const state = model.parseState(JSON.stringify({
      version: 1,
      requires: ['clip-edits-1'],
      boxes: [
        { id: 'b1', frames: 72, exact: true, trim_in: 12, trim_out: 60, speed: 2, reverse: true, prompt: 'Rev 2x' },
      ],
    }));
    let expanded = false;
    let lastTransport = null;
    const fakeStudio = Object.create(Studio.prototype);
    fakeStudio.root = document.createElement('div');
    fakeStudio.track = document.createElement('div');
    fakeStudio.root.append(fakeStudio.track);
    fakeStudio.center = document.createElement('div');
    fakeStudio.screen = document.createElement('div');
    fakeStudio.layout = { expanded: false };
    fakeStudio.playbackRate = 1;
    fakeStudio.shuttleSpeed = 0;
    fakeStudio.view = 'take';
    fakeStudio.transport = { update(payload) { lastTransport = payload; } };
    fakeStudio.host = {
      editor: {
        state,
        selected: 0,
        playheadFrame: 0,
        loopRange: true,
        setPlayhead(f) { this.playheadFrame = f; },
        activeRange: () => ({ inFrame: 4, outFrame: 10 }),
        classifyActiveRange: () => ({ kind: 'clip', boxIndex: 0 }),
        fullLink: { hidden: true },
        status: {},
      },
    };
    fakeStudio.hasSequencePlayable = () => false;
    fakeStudio.effectiveLoopPlayback = () => false;
    fakeStudio.syncVideoLoop = () => {};
    fakeStudio.syncZoomControls = () => {};
    fakeStudio.syncStageMaskPreview = () => {};
    fakeStudio._syncGrabFrameMenuItems = () => {};
    fakeStudio.isTimelineExpanded = () => expanded;
    fakeStudio.activePlayer = () => {
      const child = fakeStudio.screen.firstElementChild;
      return child?.tagName === 'VIDEO' ? { kind: 'video', video: child } : null;
    };
    fakeStudio.setView = (v) => { fakeStudio.view = v; };

    fakeStudio.showVideo('/view/rev2x.mp4', { view: 'take', box: 'b1', stacked: '' });
    const v = fakeStudio.screen.firstElementChild;
    assert.equal(v.playbackRate, 2);

    // 1. Range loop on reversed clip steps backward within [regionStart, regionEnd] and loops
    fakeStudio.playActiveRangeLoop();
    assert.equal(v._h3cReverseStepper.isRunning(), true);
    // inFrame=4 -> (60 - 4*2)/24 = 52/24; outFrame=10 -> (60 - 10*2)/24 = 40/24
    assert.ok(Math.abs(v.currentTime - 52 / 24) < 1e-6);
    stepRaf(125); // 0.125s * 2x = 0.25s (6 source frames) -> 46/24
    assert.ok(Math.abs(v.currentTime - 46 / 24) < 1e-6);
    stepRaf(200); // crosses 40/24 -> loops back to 52/24
    assert.ok(Math.abs(v.currentTime - 52 / 24) < 1e-6);
    assert.equal(v._h3cReverseStepper.isRunning(), true);

    // 2. Transport shows playing=true while reverse stepper runs, and setPlaybackRate preserves shuttleSpeed=1
    fakeStudio.shuttleSpeed = 2;
    fakeStudio.syncTransport();
    assert.equal(lastTransport.playing, true);
    fakeStudio.setPlaybackRate(1.5);
    assert.equal(fakeStudio.shuttleSpeed, 1);

    // switchTake preserves playing: true during reverse stepping
    fakeStudio.chosen = { box: 'b1', video: { filename: 'alt.mp4' } };
    fakeStudio.switchTake();
    assert.equal(fakeStudio.resumeAt.playing, true);
    fakeStudio.view = 'take';

    // Cleanup restores full-clip bounds and stops stepper
    fakeStudio._clearRegionPlayback();
    assert.equal(v._h3cReverseStepper.isRunning(), false);

    // 3. stepFrames(+1) on reversed 2x clip steps backward in source time by 2/24s, clamped to [trimIn/24, trimOut/24]
    v.currentTime = 2.0; // 48/24
    fakeStudio.stepFrames(1);
    assert.ok(Math.abs(v.currentTime - 46 / 24) < 1e-6);
    fakeStudio.stepFrames(-1);
    assert.ok(Math.abs(v.currentTime - 48 / 24) < 1e-6);

    // 4. Reverse shuttle (-1) stops reverse stepper and restores _videoPlaybackRate (not raw baseRate)
    fakeStudio.playbackRate = 1;
    fakeStudio.togglePlayback();
    fakeStudio._clearRegionPlayback?.();
    v._h3cReverseStepper.start(2.0);
    assert.equal(v._h3cReverseStepper.isRunning(), true);
    fakeStudio.shuttle(-1);
    assert.equal(v._h3cReverseStepper.isRunning(), false);
    assert.equal(v.playbackRate, 2);
    fakeStudio._stopReverseShuttle();

    // 5. applyTimelineExpanded stops reverse stepper and restores _videoPlaybackRate
    v._h3cReverseStepper.start(2.0);
    assert.equal(v._h3cReverseStepper.isRunning(), true);
    fakeStudio.layout.expanded = true;
    expanded = true;
    fakeStudio.applyTimelineExpanded();
    assert.equal(v._h3cReverseStepper.isRunning(), false);
    assert.equal(v.playbackRate, 2);

    // 6. _videoRetimeFor returns neutral retime for chosen bridge or patch views
    const chosenBridgeVid = { dataset: { view: 'chosen', box: 'b1', stacked: '' } };
    fakeStudio.chosen = { box: 'b1', bridge: true };
    assert.equal(fakeStudio._videoRetimeFor(chosenBridgeVid).speed, 1);
    assert.equal(fakeStudio._videoRetimeFor(chosenBridgeVid).reverse, false);
    fakeStudio.chosen = { box: 'b1', patch: { id: 'p1' } };
    assert.equal(fakeStudio._videoRetimeFor(chosenBridgeVid).speed, 1);
    assert.equal(fakeStudio._videoRetimeFor(chosenBridgeVid).reverse, false);

    fakeStudio.setScreen();
  } finally {
    globalThis.requestAnimationFrame = realRaf;
    globalThis.cancelAnimationFrame = realCancel;
    performance.now = realPerfNow;
  }
});

test('ExpandedTimeline shuttleForwardInline, _stepTake restart, stacked-only playback, and SequencePlayer standby preservesPitch', () => {
  const realRaf = globalThis.requestAnimationFrame;
  const realCancel = globalThis.cancelAnimationFrame;
  const realPerfNow = performance.now.bind(performance);
  let now = 8000;
  let seq = 0;
  const queue = new Map();
  globalThis.requestAnimationFrame = (cb) => { const id = ++seq; queue.set(id, cb); return id; };
  globalThis.cancelAnimationFrame = (id) => { queue.delete(id); };
  performance.now = () => now;
  const stepRaf = (ms) => {
    now += ms;
    const batch = [...queue.entries()];
    queue.clear();
    for (const [, cb] of batch) cb(now);
  };

  try {
    const state = model.parseState(JSON.stringify({
      version: 1,
      requires: ['clip-edits-1'],
      boxes: [
        { id: 'b1', frames: 48, exact: true, trim_in: 0, trim_out: 48, speed: 1, reverse: true, prompt: 'Rev' },
        { id: 'b2', frames: 48, exact: true, cut: true, speed: 2, prompt: 'Stacked only' },
      ],
    }));
    const statuses = {
      b1: { video: { file: { filename: 'b1_raw.mp4' } }, stack: { file: { filename: 'b1_stack.mp4' } } },
      b2: { stack: { file: { filename: 'b2_stack_only.mp4' } } },
    };
    const thumb1 = document.createElement('div');
    const thumb2 = document.createElement('div');
    const card1 = document.createElement('div');
    const card2 = document.createElement('div');
    const span1 = { kind: 'clip', id: 'b1', box: state.boxes[0], index: 0, baseStartFrame: 0, baseEndFrame: 48, startFrame: 0, endFrame: 48 };
    const span2 = { kind: 'clip', id: 'b2', box: state.boxes[1], index: 1, baseStartFrame: 48, baseEndFrame: 72, startFrame: 48, endFrame: 72 };
    const et = Object.create(ExpandedTimeline.prototype);
    et.root = document.createElement('div');
    et.playbackRate = 1;
    et._playheadFrame = 48;
    et._spans = { items: [span1, span2], boxSpans: { b1: span1, b2: span2 }, bridgeSpans: {} };
    et._videoNodes = new Map([
      ['b1', { card: card1, thumb: thumb1 }],
      ['b2', { card: card2, thumb: thumb2 }],
    ]);
    et._bridgeNodes = new Map();
    et._previewTake = null;
    et._inlineReverseStepper = null;
    et.editor = {
      state,
      selected: 1,
      select(i) { this.selected = i; },
      setPlayhead(f) { et._playheadFrame = f; },
      statusOf: (box) => statuses[box.id],
      host: { viewUrl },
      onPlayheadChange() {},
    };
    et._pauseComposerPreviewVideo = () => false;
    et._setPlayIcon = () => {};
    et._activeClipIndex = () => et.editor.selected;
    et._activeBox = () => et.editor.state.boxes[et.editor.selected];
    et._renderControlBar = () => {};
    et._restorePreviewTakeThumb = () => {};
    et._resolveThumbUrl = () => null;
    const takes = [
      { video: { filename: 'b1_raw.mp4' } },
      { video: { filename: 'b1_alt.mp4' } },
    ];
    et._clipTakes = () => takes;

    // 1. Stacked-only clip b2 works in toggleSelectedPlayback, togglePlaybackAtPlayhead, and startInlinePlayback
    assert.equal(et.toggleSelectedPlayback(), true);
    assert.equal(et._inlineVideoEl.src, '/view/b2_stack_only.mp4');
    et._stopInlineVideo();
    assert.equal(et.togglePlaybackAtPlayhead(), true);
    assert.equal(et._inlineVideoEl.src, '/view/b2_stack_only.mp4');
    et._stopInlineVideo();
    assert.ok(et.startInlinePlayback());
    assert.equal(et._inlineVideoEl.src, '/view/b2_stack_only.mp4');
    et._stopInlineVideo();

    // 2. _stepTake() restarts via _stopInlineVideo + _playClip, switching between stacked (take 0) and unstacked reverse (take 1)
    et.editor.selected = 0;
    et._playClip(span1, card1, thumb1);
    assert.equal(et._inlineVideoEl.src, '/view/b1_stack.mp4');
    assert.equal(et._inlineReverseStepper, null);

    et._stepTake(state.boxes[0], takes, 1); // preview alt take (unstacked, reversed)
    assert.equal(et._inlineVideoEl.src, '/view/b1_alt.mp4');
    assert.ok(et._inlineReverseStepper?.isRunning(), 'alt take on reversed clip should start reverse stepper');

    // 3. shuttleForwardInline updates/reanchors _inlineReverseStepper instead of calling inlineVid.play()
    let playCalls = 0;
    et._inlineVideoEl.play = () => { playCalls += 1; return Promise.resolve(); };
    const vid = et.shuttleForwardInline(2);
    assert.equal(vid, et._inlineVideoEl);
    assert.equal(playCalls, 0, 'shuttleForwardInline must not call video.play() when reverse stepper is active');
    stepRaf(250); // 0.25s at 2x shuttle -> 0.5s backward from 2.0 -> 1.5
    assert.ok(Math.abs(et._inlineVideoEl.currentTime - 1.5) < 1e-6);

    // Step back to take 0 -> stops reverse stepper and reloads stacked file
    et._stepTake(state.boxes[0], takes, 0);
    assert.equal(et._inlineVideoEl.src, '/view/b1_stack.mp4');
    assert.equal(et._inlineReverseStepper, null);
    et._stopInlineVideo();

    // 4. SequencePlayer._maybePreloadStandby applies preservesPitch immediately on standby slot
    const seqState = model.parseState(JSON.stringify({
      version: 1,
      requires: ['clip-edits-1'],
      boxes: [
        { id: 's1', frames: 48, exact: true, speed: 1, prompt: 'Normal' },
        { id: 's2', frames: 48, exact: true, cut: true, speed: 2, audio_pitch_preserve: false, prompt: 'Varispeed' },
      ],
    }));
    const seqStatus = {
      boxes: [
        { id: 's1', status: 'done', has_video: true, frames: 48, video: { filename: 's1.mp4', type: 'output' } },
        { id: 's2', status: 'done', has_video: true, frames: 48, video: { filename: 's2.mp4', type: 'output' } },
      ],
    };
    const player = new SequencePlayer(buildSequencePlaylist(seqState, seqStatus, viewUrl));
    player._standbySlot().preservesPitch = true;
    player._standbyMeta = null;
    player._maybePreloadStandby();
    assert.equal(player._standbySlot().preservesPitch, false);
    player.destroy();
  } finally {
    globalThis.requestAnimationFrame = realRaf;
    globalThis.cancelAnimationFrame = realCancel;
    performance.now = realPerfNow;
  }
});

test('SequencePlayer._syncCutTransitionAudio preserves audio_pitch_preserve across seek, pause/resume, and back-to-back L-cut to J-cut transitions', () => {
  const realRaf = globalThis.requestAnimationFrame;
  const realCancel = globalThis.cancelAnimationFrame;
  const queue = new Map();
  let seq = 0;
  globalThis.requestAnimationFrame = (cb) => { const id = ++seq; queue.set(id, cb); return id; };
  globalThis.cancelAnimationFrame = (id) => { queue.delete(id); };

  try {
    // Three clips with handles (trim_in=12, trim_out=60 on 72-frame clips):
    // - b1: varispeed 2x with audio_pitch_preserve: false (visible 24f = 1.0s)
    // - b2: normal 1x with audio_pitch_preserve: true (visible 48f = 2.0s)
    // - b3: varispeed 0.5x with audio_pitch_preserve: false (visible 96f = 4.0s)
    // Cut transitions:
    // - before b2: L-cut (audio_offset: +12 -> b1 trails 0.5s into b2 on standby)
    // - before b3: J-cut (audio_offset: -12 -> b3 pre-rolls 0.5s before cut on standby)
    const state = model.parseState(JSON.stringify({
      version: 1,
      requires: ['clip-edits-1'],
      boxes: [
        { id: 'b1', frames: 72, exact: true, trim_in: 12, trim_out: 60, speed: 2, audio_pitch_preserve: false, prompt: 'Varispeed L-cut source' },
        { id: 'b2', frames: 72, exact: true, cut: true, trim_in: 12, trim_out: 60, speed: 1, prompt: 'Middle normal clip' },
        { id: 'b3', frames: 72, exact: true, cut: true, trim_in: 12, trim_out: 60, speed: 0.5, audio_pitch_preserve: false, prompt: 'Varispeed J-cut target' },
      ],
      cut_transitions: [
        { before: 'b2', type: 'none', frames: 0, audio_offset: 12, audio_crossfade: 4 },
        { before: 'b3', type: 'none', frames: 0, audio_offset: -12, audio_crossfade: 4 },
      ],
    }));
    const status = {
      boxes: [
        { id: 'b1', status: 'done', has_video: true, frames: 72, video: { filename: 'b1.mp4', type: 'output' } },
        { id: 'b2', status: 'done', has_video: true, frames: 72, video: { filename: 'b2.mp4', type: 'output' } },
        { id: 'b3', status: 'done', has_video: true, frames: 72, video: { filename: 'b3.mp4', type: 'output' } },
      ],
    };
    const playlist = buildSequencePlaylist(state, status, viewUrl);
    assert.equal(playlist.cutTransitions.length, 2);

    const player = new SequencePlayer(playlist);
    const seg1 = playlist.segments[1]; // b2: starts at 1.0s, ends at 3.0s

    // 1. Seek directly into the J-cut window before b3 (2.5s..3.0s): standby plays b3 (audio_pitch_preserve: false)
    const jCutTime = seg1.outputEndSec - 0.25;
    player.seek(jCutTime);
    assert.equal(player._standbyMeta?.role, 'pre_cut');
    assert.equal(player._standbySlot().preservesPitch, false);
    assert.equal(player._standbySlot().mozPreservesPitch, false);
    assert.equal(player._standbySlot().webkitPreservesPitch, false);

    // 2. Play, pause, and resume inside the J-cut transition window: standby must retain preservesPitch=false
    player.play();
    assert.equal(player._standbySlot().preservesPitch, false);
    player.pause();
    assert.equal(player._standbyMeta, null);
    player.play();
    assert.equal(player._standbyMeta?.role, 'pre_cut');
    assert.equal(player._standbySlot().preservesPitch, false);
    assert.equal(player._standbySlot().mozPreservesPitch, false);
    assert.equal(player._standbySlot().webkitPreservesPitch, false);

    // 3. Back-to-back trailing L-cut (b1, audio_pitch_preserve: false) -> pre-cut J-cut (b3, audio_pitch_preserve: true)
    state.boxes[2].audio_pitch_preserve = true;
    const playlist2 = buildSequencePlaylist(state, status, viewUrl);
    player.updatePlaylist(playlist2);
    const seg1b = playlist2.segments[1];

    // Enter trailing L-cut window at start of b2: standby plays b1 (audio_pitch_preserve: false)
    player.seek(seg1b.outputStartSec + 0.1);
    assert.equal(player._standbyMeta?.role, 'trailing');
    assert.equal(player._standbySlot().preservesPitch, false);

    // Move straight into pre-cut J-cut window for b3 (now audio_pitch_preserve: true): standby must restore true
    player._outputTime = seg1b.outputEndSec - 0.1;
    player._syncCutTransitionAudio({ forceSeek: false, allowCurve: true });
    assert.equal(player._standbyMeta?.role, 'pre_cut');
    assert.equal(player._standbySlot().preservesPitch, true);
    assert.equal(player._standbySlot().mozPreservesPitch, true);
    assert.equal(player._standbySlot().webkitPreservesPitch, true);

    player.destroy();
  } finally {
    globalThis.requestAnimationFrame = realRaf;
    globalThis.cancelAnimationFrame = realCancel;
  }
});
