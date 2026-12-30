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
