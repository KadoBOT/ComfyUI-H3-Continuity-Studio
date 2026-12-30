import test from 'node:test';
import assert from 'node:assert/strict';

import {
  applyVideoPitchPreserve,
  clampPlaybackRate,
  createReverseVideoStepper,
  sourceSecondsToTimelineFrame,
  takeTimelineFrame,
  takeVideoSeconds,
  timelineOffsetToSourceFrame,
} from '../../web/h3c_partial_video.mjs';
import { FPS, retimedFrames } from '../../web/h3c_timeline_model.mjs';

const SPEEDS = [0.25, 0.5, 1, 2, 4];

test('timelineOffsetToSourceFrame maps offsets across 0.25x, 0.5x, 1x, 2x, 4x for forward, reversed, trimmed, untrimmed, and stacked clips', () => {
  // Unstacked 2x clip at timeline offset 10 resolves to trimIn + 20
  assert.equal(
    timelineOffsetToSourceFrame(10, { trimIn: 12, trimOut: 60, speed: 2, reverse: false, stacked: false, fps: FPS }),
    32,
  );
  // Reversed clip at offset 0 resolves to trimOut - 1
  assert.equal(
    timelineOffsetToSourceFrame(0, { trimIn: 12, trimOut: 60, speed: 1, reverse: true, stacked: false, fps: FPS }),
    59,
  );

  for (const speed of SPEEDS) {
    // Untrimmed [0, 48)
    const untrimmedVis = retimedFrames(48, speed);
    assert.equal(
      timelineOffsetToSourceFrame(0, { trimIn: 0, trimOut: 48, speed, reverse: false, stacked: false }),
      0,
      `untrimmed forward start at ${speed}x`,
    );
    assert.equal(
      timelineOffsetToSourceFrame(0, { trimIn: 0, trimOut: 48, speed, reverse: true, stacked: false }),
      47,
      `untrimmed reverse start at ${speed}x`,
    );
    const midOffset = Math.min(10, untrimmedVis - 1);
    const expectedScaled = speed === 1 ? midOffset : Math.floor(midOffset * speed + 0.5);
    assert.equal(
      timelineOffsetToSourceFrame(midOffset, { trimIn: 0, trimOut: 48, speed, reverse: false, stacked: false }),
      Math.min(47, expectedScaled),
      `untrimmed forward mid at ${speed}x`,
    );
    assert.equal(
      timelineOffsetToSourceFrame(midOffset, { trimIn: 0, trimOut: 48, speed, reverse: true, stacked: false }),
      Math.max(0, 47 - expectedScaled),
      `untrimmed reverse mid at ${speed}x`,
    );

    // Trimmed [10, 50)
    const trimmedVis = retimedFrames(40, speed);
    const tMid = Math.min(6, trimmedVis - 1);
    const tScaled = speed === 1 ? tMid : Math.floor(tMid * speed + 0.5);
    assert.equal(
      timelineOffsetToSourceFrame(tMid, { trimIn: 10, trimOut: 50, speed, reverse: false, stacked: false }),
      Math.min(49, 10 + tScaled),
      `trimmed forward mid at ${speed}x`,
    );
    assert.equal(
      timelineOffsetToSourceFrame(tMid, { trimIn: 10, trimOut: 50, speed, reverse: true, stacked: false }),
      Math.max(10, 49 - tScaled),
      `trimmed reverse mid at ${speed}x`,
    );

    // Stacked clips bake trims and retiming so offset is passed through directly without double-applying
    assert.equal(
      timelineOffsetToSourceFrame(tMid, { trimIn: 10, trimOut: trimmedVis, speed, reverse: true, stacked: true }),
      tMid,
      `stacked ignores speed/reverse/trimIn at ${speed}x`,
    );
    assert.equal(
      timelineOffsetToSourceFrame(tMid, { trimIn: 10, trimOut: trimmedVis, speed, reverse: false, stacked: true }),
      tMid,
      `stacked forward ignores speed/trimIn at ${speed}x`,
    );
  }
});

test('takeTimelineFrame, takeVideoSeconds, and sourceSecondsToTimelineFrame round-trip across speeds, reverse, trim, and stacked', () => {
  const startFrame = 100;
  for (const speed of SPEEDS) {
    for (const reverse of [false, true]) {
      for (const [trimIn, trimOut] of [[0, 48], [8, 40]]) {
        const trimmedLen = trimOut - trimIn;
        const vis = retimedFrames(trimmedLen, speed);
        const midFrame = startFrame + Math.floor(vis / 2);

        // Unstacked round-trip
        const sec = takeVideoSeconds(startFrame, vis, trimIn, midFrame, { trimmed: false, fps: FPS, speed, reverse, trimOut });
        assert.notEqual(sec, null, `expected valid seconds for speed=${speed} reverse=${reverse}`);
        const back = takeTimelineFrame(startFrame, vis, trimIn, sec, { trimmed: false, fps: FPS, speed, reverse, trimOut });
        assert.ok(
          Math.abs(back - midFrame) < 1e-6,
          `round-trip mismatch speed=${speed} reverse=${reverse} trim=[${trimIn},${trimOut}): got ${back}, want ${midFrame}`,
        );
        const viaShared = sourceSecondsToTimelineFrame(sec, {
          startFrame,
          visibleCount: vis,
          trimIn,
          trimOut,
          speed,
          reverse,
          stacked: false,
          fps: FPS,
        });
        assert.equal(viaShared, back);

        // Stacked (trimmed: true) round-trip ignores speed/reverse/trimIn
        const stackedSec = takeVideoSeconds(startFrame, vis, trimIn, midFrame, { trimmed: true, fps: FPS, speed, reverse, trimOut });
        assert.equal(stackedSec, (midFrame - startFrame) / FPS);
        const stackedBack = takeTimelineFrame(startFrame, vis, trimIn, stackedSec, { trimmed: true, fps: FPS, speed, reverse, trimOut });
        assert.ok(Math.abs(stackedBack - midFrame) < 1e-6);
      }
    }
  }

  // Out-of-range frames still return null
  assert.equal(takeVideoSeconds(100, 24, 0, 99, { speed: 2 }), null);
  assert.equal(takeVideoSeconds(100, 24, 0, 124, { speed: 2 }), null);

  // Backward-compatible defaults (speed=1, reverse=false)
  assert.equal(takeVideoSeconds(50, 30, 10, 60), 20 / 24);
  assert.equal(takeTimelineFrame(50, 30, 10, 20 / 24), 60);
});

test('clampPlaybackRate clamps to browser-safe [0.0625, 16] range and applyVideoPitchPreserve sets standard and vendor flags', () => {
  assert.equal(clampPlaybackRate(0.01), 0.0625);
  assert.equal(clampPlaybackRate(0.25 * 0.25), 0.0625);
  assert.equal(clampPlaybackRate(1), 1);
  assert.equal(clampPlaybackRate(4 * 4), 16);
  assert.equal(clampPlaybackRate(32), 16);
  assert.equal(clampPlaybackRate(NaN), 1);
  assert.equal(clampPlaybackRate(-2), 1);

  const video = {};
  applyVideoPitchPreserve(video, false);
  assert.equal(video.preservesPitch, false);
  assert.equal(video.mozPreservesPitch, false);
  assert.equal(video.webkitPreservesPitch, false);

  applyVideoPitchPreserve(video, true);
  assert.equal(video.preservesPitch, true);
  assert.equal(video.mozPreservesPitch, true);
  assert.equal(video.webkitPreservesPitch, true);
});

test('createReverseVideoStepper steps backward at effective rate, loops, and stops cleanly', () => {
  const realRaf = globalThis.requestAnimationFrame;
  const realCancel = globalThis.cancelAnimationFrame;
  const realPerfNow = performance.now.bind(performance);
  let now = 1000;
  let seq = 0;
  const queue = new Map();
  globalThis.requestAnimationFrame = (cb) => { const id = ++seq; queue.set(id, cb); return id; };
  globalThis.cancelAnimationFrame = (id) => { queue.delete(id); };
  performance.now = () => now;

  const step = (ms) => {
    now += ms;
    const batch = [...queue.entries()];
    queue.clear();
    for (const [, cb] of batch) cb(now);
  };

  try {
    const video = { currentTime: 0, seeking: false, paused: false, pause() { this.paused = true; } };
    const frames = [];
    let ended = 0;
    const stepper = createReverseVideoStepper(video, {
      startSec: 0.5,
      endSec: 2.0,
      getRate: () => 2,
      fps: 24,
      loop: false,
      onFrame: (sec) => frames.push(sec),
      onEnded: () => { ended += 1; },
    });

    stepper.start();
    assert.equal(video.paused, true);
    assert.equal(stepper.isRunning(), true);
    assert.equal(video.currentTime, 2.0);

    // 250ms at 2x rate -> 0.5s backward -> 1.5s
    step(250);
    assert.ok(Math.abs(video.currentTime - 1.5) < 1e-6);

    // Another 600ms -> 1.2s backward -> reaches 0.5s and ends
    step(600);
    assert.equal(video.currentTime, 0.5);
    assert.equal(stepper.isRunning(), false);
    assert.equal(ended, 1);
    assert.ok(frames.length >= 3);
  } finally {
    globalThis.requestAnimationFrame = realRaf;
    globalThis.cancelAnimationFrame = realCancel;
    performance.now = realPerfNow;
  }
});

test('timelineOffsetToSourceFrame clamps forward when trimOut === trimIn and reanchor preserves 0 and seeking target', () => {
  assert.equal(
    timelineOffsetToSourceFrame(5, { trimIn: 10, trimOut: 10, speed: 2, reverse: false, stacked: false }),
    10,
  );

  const realRaf = globalThis.requestAnimationFrame;
  const realCancel = globalThis.cancelAnimationFrame;
  const realPerfNow = performance.now.bind(performance);
  let now = 5000;
  let seq = 0;
  const queue = new Map();
  globalThis.requestAnimationFrame = (cb) => { const id = ++seq; queue.set(id, cb); return id; };
  globalThis.cancelAnimationFrame = (id) => { queue.delete(id); };
  performance.now = () => now;
  const step = (ms) => {
    now += ms;
    const batch = [...queue.entries()];
    queue.clear();
    for (const [, cb] of batch) cb(now);
  };

  try {
    // 1. reanchor() at currentTime === 0 stays at 0 (does not treat 0 as falsy and jump to hi)
    const video0 = { currentTime: 0, seeking: false, paused: true, pause() { this.paused = true; } };
    const frames0 = [];
    const stepper0 = createReverseVideoStepper(video0, {
      startSec: 0,
      endSec: 2.0,
      getRate: () => 1,
      fps: 24,
      loop: false,
      onFrame: (sec) => frames0.push(sec),
    });
    stepper0.start(1.0);
    video0.currentTime = 0;
    stepper0.reanchor();
    step(100);
    assert.equal(video0.currentTime, 0);
    assert.equal(stepper0.isRunning(), false);

    // 2. reanchor() while video.seeking === true prefers lastTargetSec over stale currentTime
    const videoSeek = { currentTime: 2.0, seeking: false, paused: true, pause() { this.paused = true; } };
    let rate = 1;
    const stepperSeek = createReverseVideoStepper(videoSeek, {
      startSec: 0,
      endSec: 2.0,
      getRate: () => rate,
      fps: 24,
      loop: false,
    });
    stepperSeek.start(2.0);
    step(500); // lastTargetSec -> 1.5
    assert.ok(Math.abs(videoSeek.currentTime - 1.5) < 1e-6);
    videoSeek.seeking = true;
    videoSeek.currentTime = 2.0; // stale currentTime during seek
    rate = 2;
    stepperSeek.reanchor();
    videoSeek.seeking = false;
    step(250); // 0.25s at 2x = 0.5s backward from 1.5 -> 1.0 (not 1.5 from stale 2.0!)
    assert.ok(Math.abs(videoSeek.currentTime - 1.0) < 1e-6);
    stepperSeek.stop();
  } finally {
    globalThis.requestAnimationFrame = realRaf;
    globalThis.cancelAnimationFrame = realCancel;
    performance.now = realPerfNow;
  }
});
