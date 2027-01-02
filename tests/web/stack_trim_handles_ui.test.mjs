// Regression tests for Studio UI consumers of stacked clips with baked trim handles.
import test from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from './fake_dom.mjs';

installDom();

import * as model from '../../web/h3c_timeline_model.mjs';
import {
  timelineOffsetToSourceFrame,
  sourceSecondsToTimelineFrame,
  takeTimelineFrame,
  takeVideoSeconds,
} from '../../web/h3c_partial_video.mjs';
import { resolvePrecedingLeadIn } from '../../web/h3c_compare_player.mjs';
import { resolveSeamSources } from '../../web/h3c_seam_inspector.mjs';
import { resolveCardVideoFile, StoryboardView } from '../../web/h3c_storyboard_view.mjs';
import { resolveSequenceMatchFrame, executeMatchFrame } from '../../web/h3c_frame_capture.mjs';
import { Studio } from '../../web/h3c_studio.mjs';
import { ExpandedTimeline } from '../../web/h3c_expanded_timeline.mjs';

test('partial_video mapping helpers honor baked stack headHandle and fall back to 0', () => {
  // Forward mapping: timeline offset -> source frame
  assert.equal(timelineOffsetToSourceFrame(0, { stacked: true, headHandle: 12, trimOut: 48 }), 12);
  assert.equal(timelineOffsetToSourceFrame(47, { stacked: true, headHandle: 12, trimOut: 48 }), 59);
  assert.equal(timelineOffsetToSourceFrame(99, { stacked: true, headHandle: 12, trimOut: 48 }), 59);
  assert.equal(timelineOffsetToSourceFrame(5, { stacked: true }), 5);

  // Reverse mapping: video seconds -> timeline frame
  assert.equal(
    sourceSecondsToTimelineFrame(12 / 24, { startFrame: 100, visibleCount: 48, stacked: true, headHandle: 12, fps: 24 }),
    100,
  );
  assert.equal(
    sourceSecondsToTimelineFrame(36 / 24, { startFrame: 100, visibleCount: 48, stacked: true, headHandle: 12, fps: 24 }),
    124,
  );
  // Seconds inside pre-cut head handle clamp to startFrame
  assert.equal(
    sourceSecondsToTimelineFrame(4 / 24, { startFrame: 100, visibleCount: 48, stacked: true, headHandle: 12, fps: 24 }),
    100,
  );
  // takeTimelineFrame & takeVideoSeconds round-trip
  assert.equal(
    takeVideoSeconds(100, 48, 20, 100, { trimmed: true, headHandle: 12, fps: 24 }),
    12 / 24,
  );
  assert.equal(
    takeVideoSeconds(100, 48, 20, 124, { trimmed: true, headHandle: 12, fps: 24 }),
    36 / 24,
  );
  assert.equal(
    takeTimelineFrame(100, 48, 20, 36 / 24, { trimmed: true, headHandle: 12, fps: 24 }),
    124,
  );
});

test('projectClipFrame honors headHandle for stacked mediaFrame and visibleOffset', () => {
  const state = {
    boxes: [{ id: 'c1', frames: 96, trim_in: 20, trim_out: 68 }],
  };
  const fromMedia = model.projectClipFrame(state, 0, { mediaFrame: 12, stacked: true, headHandle: 12 });
  assert.equal(fromMedia.visibleFrame, 0);
  assert.equal(fromMedia.sourceFrame, 20);
  assert.equal(fromMedia.outputFrame, 12);

  const fromVis = model.projectClipFrame(state, 0, { visibleOffset: 10, stacked: true, headHandle: 12 });
  assert.equal(fromVis.visibleFrame, 10);
  assert.equal(fromVis.sourceFrame, 30);
  assert.equal(fromVis.outputFrame, 22);
});

test('Compare Player resolvePrecedingLeadIn bounds padded stacked clip to [headHandle, headHandle + visible]', () => {
  const state = {
    boxes: [
      { id: 'a', frames: 96, trim_in: 12, trim_out: 60 },
      { id: 'b', frames: 48, cut: true },
    ],
  };
  const status = {
    boxes: [
      {
        id: 'a',
        status: 'ready',
        stack: {
          file: { filename: 'stack@a.mp4', subfolder: 'seq', type: 'output' },
          fps: 24,
          frames: 72, // 12 head + 48 visible + 12 tail
          head_handle_frames: 12,
          tail_handle_frames: 12,
        },
      },
      {
        id: 'b',
        status: 'ready',
        video: { file: { filename: '002_b.mp4', subfolder: 'seq', type: 'output' }, fps: 24, frames: 48 },
      },
    ],
  };
  const editor = {
    state,
    status,
    host: { viewUrl: (f) => `/view?filename=${f.filename}` },
  };
  const lead = resolvePrecedingLeadIn(editor, { kind: 'box', boxId: 'b' }, { leadInSec: 1.0 });
  assert.equal(lead.available, true);
  // Visible end is (12 + 48) / 24 = 2.5s (NOT 72 / 24 = 3.0s inside tail handle).
  assert.ok(Math.abs(lead.endSec - 2.5) < 1e-6, `expected endSec=2.5, got ${lead.endSec}`);
  assert.ok(Math.abs(lead.startSec - 1.5) < 1e-6, `expected startSec=1.5, got ${lead.startSec}`);

  // When leadInSec exceeds visible duration, startSec clamps at headHandle / 24 = 0.5s (never 0s).
  const longLead = resolvePrecedingLeadIn(editor, { kind: 'box', boxId: 'b' }, { leadInSec: 5.0 });
  assert.ok(Math.abs(longLead.startSec - 0.5) < 1e-6, `expected startSec=0.5, got ${longLead.startSec}`);
  assert.ok(Math.abs(longLead.endSec - 2.5) < 1e-6, `expected endSec=2.5, got ${longLead.endSec}`);
});

test('Seam Inspector converts 24 fps stack offsets via model.FPS even for 48 fps stacked clips', () => {
  const state = {
    boxes: [
      { id: 'a', frames: 72, trim_in: 12, trim_out: 60 },
      { id: 'b', frames: 72, trim_in: 12, trim_out: 60, cut: true },
    ],
  };
  const status = {
    boxes: [
      {
        id: 'a',
        status: 'ready',
        stack: {
          file: { filename: 'stack@a.mp4', subfolder: 'seq', type: 'output' },
          fps: 48,
          frames: 144, // 72 @ 24fps = 144 @ 48fps (3.0s total)
          head_handle_frames: 12, // 0.5s
          tail_handle_frames: 12, // 0.5s
        },
      },
      {
        id: 'b',
        status: 'ready',
        stack: {
          file: { filename: 'stack@b.mp4', subfolder: 'seq', type: 'output' },
          fps: 48,
          frames: 144,
          head_handle_frames: 12,
          tail_handle_frames: 12,
        },
      },
    ],
  };
  const res = resolveSeamSources(state, status, {
    index: 1,
    viewUrl: (f) => `/view?filename=${f.filename}`,
  });
  // Outgoing edge of clip A: targetRawFrame = 59, trimIn = 12 => (12 + 47 + 0.05) / 24 = 2.4604s (NOT / 48 = 1.23s).
  assert.ok(
    Math.abs(res.frameA.seekSeconds - (59.05 / 24)) < 1e-4,
    `expected frameA ~${59.05 / 24}, got ${res.frameA.seekSeconds}`,
  );
  // Incoming edge of clip B: targetRawFrame = 12, trimIn = 12 => (12 + 0 + 0.02) / 24 = 0.5008s (NOT / 48 = 0.25s).
  assert.ok(
    Math.abs(res.frameB.seekSeconds - (12.02 / 24)) < 1e-4,
    `expected frameB ~${12.02 / 24}, got ${res.frameB.seekSeconds}`,
  );
});

test('Storyboard View resolveCardVideoFile and playCardVideo honor baked stack trim handles', () => {
  const box = { id: 'a', frames: 72, trim_in: 12, trim_out: 60 };
  const statusEntry = {
    id: 'a',
    status: 'ready',
    stack: {
      file: { filename: 'stack@a.mp4', subfolder: 'seq', type: 'output' },
      fps: 24,
      frames: 72,
      head_handle_frames: 12,
      tail_handle_frames: 12,
    },
  };
  const editor = {
    state: { boxes: [box] },
    statusOf: () => statusEntry,
    host: { viewUrl: (f) => `/view?filename=${f.filename}` },
  };
  const resolved = resolveCardVideoFile(editor, box);
  assert.equal(resolved.isStacked, true);
  assert.equal(resolved.headHandleFrames, 12);
  assert.equal(resolved.tailHandleFrames, 12);

  const stage = document.createElement('div');
  const card = document.createElement('div');
  const btn = document.createElement('button');
  const view = new StoryboardView({ editor });
  const ok = view.playCardVideo({ index: 0, box }, card, stage, btn);
  assert.equal(ok, true);
  const vid = view._inlineVideoEl;
  assert.ok(vid);
  // Must NOT use native loop because handles are baked in; must seek to headHandle / 24 on loadedmetadata.
  assert.equal(vid.loop, false);
  vid.dispatchEvent(new Event('loadedmetadata'));
  assert.ok(Math.abs(vid.currentTime - 0.5) < 1e-6, `expected initial seek 0.5s, got ${vid.currentTime}`);
  // Advancing past visible end (12 + 48) / 24 = 2.5s must loop back to 0.5s.
  vid.currentTime = 2.5;
  vid.dispatchEvent(new Event('timeupdate'));
  assert.ok(Math.abs(vid.currentTime - 0.5) < 1e-6, `expected wrap to 0.5s, got ${vid.currentTime}`);
  view.stopInlineVideo();
});

test('Frame Capture resolveSequenceMatchFrame and performMatchFrame honor stack head_handle_frames', () => {
  const state = {
    boxes: [{ id: 'a', frames: 72, trim_in: 12, trim_out: 60 }],
  };
  const status = {
    boxes: [
      {
        id: 'a',
        status: 'ready',
        stack: {
          file: { filename: 'stack@a.mp4', subfolder: 'seq', type: 'output' },
          fps: 24,
          frames: 72,
          head_handle_frames: 12,
          tail_handle_frames: 12,
        },
      },
    ],
  };
  // At 1.0s in stack@a.mp4 (frame 24), with head_handle_frames=12, visibleFrame=12, sourceFrame=24.
  const match = resolveSequenceMatchFrame(state, {
    status,
    view: 'take',
    activeBoxId: 'a',
    stacked: true,
    outputTimeSec: 1.0,
    fps: 24,
  });
  assert.equal(match.visibleFrame, 12);
  assert.equal(match.sourceFrame, 24);
  assert.equal(match.outputFrame, 24);

  // performMatchFrame seeks stacked take video to (headHandle + visibleFrame) / 24 = 24 / 24 = 1.0s.
  const studioRoot = document.createElement('div');
  studioRoot.className = 'h3cx-studio';
  const screen = document.createElement('div');
  screen.className = 'h3cx-screen';
  const video = document.createElement('video');
  video.dataset.view = 'take';
  video.dataset.box = 'a';
  video.dataset.stacked = '1';
  video.pause = () => {};
  screen.append(video);
  studioRoot.append(screen);

  const editor = {
    state,
    status,
    root: studioRoot,
    selected: 0,
    select: () => {},
    setPlayhead: () => {},
    inspect: () => {},
  };
  executeMatchFrame(editor, match, { dispatchNode: studioRoot, fps: 24 });
  assert.ok(Math.abs(video.currentTime - 1.0) < 1e-6, `expected seek 1.0s, got ${video.currentTime}`);
});

test('Studio single-clip viewer disables native loop on padded stacks, clamps head handle, wraps on ended, and handles readyState >= 1', () => {
  const box = { id: 'a', frames: 60, exact: true, trim_in: 12 }; // head-trimmed-only: headHandle=12, tailHandle=0, visible=48
  const statusEntry = {
    id: 'a',
    status: 'ready',
    stack: {
      file: { filename: 'stack@a.mp4', subfolder: 'seq', type: 'output' },
      fps: 24,
      frames: 60,
      head_handle_frames: 12,
      tail_handle_frames: 0,
    },
  };
  const editor = {
    state: { boxes: [box] },
    statusOf: () => statusEntry,
    loopRange: false,
  };
  const studio = Object.create(Studio.prototype);
  studio.host = { editor };
  studio.screen = document.createElement('div');
  studio.view = 'take';
  studio.chosen = null;
  studio.sequencePlayer = null;
  studio._clearRegionPlayback = null;
  studio._lastLoopHost = studio.host;
  studio._lastProjectLoopEnabled = false;
  studio._loopPlaybackOverride = true;
  studio.playbackRate = 1;
  studio.shuttleSpeed = 0;
  studio.syncPlayhead = () => {};
  studio.syncTransport = () => {};
  studio.isTimelineExpanded = () => false;
  studio.setScreen = (node) => {
    studio.screen.replaceChildren(node);
  };

  // 1. Mount a padded stack video; native loop must be false even though logical loop is enabled.
  studio.showVideo('/view?filename=stack@a.mp4', { view: 'take', box: 'a', stacked: '1' });
  const video = studio.screen.firstElementChild;
  assert.ok(video);
  assert.equal(video.loop, false, 'native video.loop must be false for padded stacks');

  // 2. While playing, if currentTime drifts to 0.0s (inside head handle), timeupdate clamps it to 0.5s (12/24).
  video.paused = false;
  video.currentTime = 0;
  video.dispatchEvent(new Event('timeupdate'));
  assert.ok(Math.abs(video.currentTime - 0.5) < 1e-6, `expected head clamp to 0.5s, got ${video.currentTime}`);

  // 3. When ended fires with logical loop enabled, it wraps to 0.5s and calls play().
  let playCalls = 0;
  video.play = () => { playCalls += 1; return Promise.resolve(); };
  video.currentTime = 2.5;
  video.dispatchEvent(new Event('ended'));
  assert.ok(Math.abs(video.currentTime - 0.5) < 1e-6, `expected ended loop wrap to 0.5s, got ${video.currentTime}`);
  assert.equal(playCalls, 1);

  // 4. When timeupdate hits maxSec (2.5s) with loop enabled, it wraps to 0.5s; with loop disabled, it pauses at 2.5s.
  video.paused = false;
  video.currentTime = 2.5;
  video.dispatchEvent(new Event('timeupdate'));
  assert.ok(Math.abs(video.currentTime - 0.5) < 1e-6, `expected timeupdate wrap to 0.5s, got ${video.currentTime}`);

  studio._loopPlaybackOverride = false;
  let pauseCalls = 0;
  video.pause = () => { video.paused = true; pauseCalls += 1; };
  video.paused = false;
  video.currentTime = 2.5;
  video.dispatchEvent(new Event('timeupdate'));
  assert.equal(pauseCalls, 1);
  assert.ok(Math.abs(video.currentTime - 2.5) < 1e-6, `expected pause at 2.5s, got ${video.currentTime}`);

  // 5. Cached video (readyState >= 1) clamps immediately on showVideo without waiting for loadedmetadata.
  const origCreateElement = document.createElement.bind(document);
  document.createElement = (tag) => {
    const node = origCreateElement(tag);
    if (tag === 'video') node.readyState = 1;
    return node;
  };
  try {
    studio.screen.replaceChildren();
    studio.showVideo('/view?filename=stack@a.mp4&cached=1', { view: 'take', box: 'a', stacked: '1' });
    const cachedVideo = studio.screen.firstElementChild;
    assert.ok(Math.abs(cachedVideo.currentTime - 0.5) < 1e-6, `expected immediate readyState>=1 clamp to 0.5s, got ${cachedVideo.currentTime}`);
  } finally {
    document.createElement = origCreateElement;
  }
});

test('ExpandedTimeline _playClip bounds padded stacked clip and wraps on timeupdate and ended', () => {
  const box = { id: 'a', frames: 72, trim_in: 12, trim_out: 60 };
  const statusEntry = {
    id: 'a',
    status: 'ready',
    stack: {
      file: { filename: 'stack@a.mp4', subfolder: 'seq', type: 'output' },
      fps: 24,
      frames: 72,
      head_handle_frames: 12,
      tail_handle_frames: 12,
    },
  };
  const playheads = [];
  const editor = {
    state: { boxes: [box] },
    selected: 0,
    select: () => {},
    statusOf: () => statusEntry,
    setPlayhead: (f) => playheads.push(f),
    onPlayheadChange: () => {},
    host: { viewUrl: (f) => `/view?filename=${f.filename}` },
  };
  const et = Object.create(ExpandedTimeline.prototype);
  et.editor = editor;
  et.root = document.createElement('div');
  et._videoNodes = new Map();
  et._playheadFrame = 0;
  et._playingKey = null;
  et._playingLayerId = null;
  et._inlineVideoEl = null;
  et._previewTake = null;
  et._stopInlineVideo = () => {};
  et._pauseComposerPreviewVideo = () => false;
  et._applyVideoPlaybackRate = () => {};
  et._setPlayIcon = () => {};

  const card = document.createElement('div');
  const thumb = document.createElement('div');
  const spanItem = {
    index: 0,
    box,
    baseStartFrame: 100,
    baseEndFrame: 148,
    startFrame: 100,
    endFrame: 148,
  };
  et._playClip(spanItem, card, thumb, null);
  const vid = et._inlineVideoEl;
  assert.ok(vid);
  assert.equal(vid.loop, false, 'ExpandedTimeline must disable native loop on padded stacks');

  // loadedmetadata seeks to headHandle / 24 = 0.5s.
  vid.dispatchEvent(new Event('loadedmetadata'));
  assert.ok(Math.abs(vid.currentTime - 0.5) < 1e-6, `expected initial seek 0.5s, got ${vid.currentTime}`);

  // timeupdate at visible end (12 + 48) / 24 = 2.5s wraps to 0.5s and resets playhead to baseStartFrame.
  let playCalls = 0;
  vid.play = () => { playCalls += 1; return Promise.resolve(); };
  vid.currentTime = 2.5;
  vid.dispatchEvent(new Event('timeupdate'));
  assert.ok(Math.abs(vid.currentTime - 0.5) < 1e-6, `expected timeupdate wrap to 0.5s, got ${vid.currentTime}`);
  assert.equal(playheads[playheads.length - 1], 100);
  assert.equal(playCalls, 1);

  // ended also wraps to 0.5s and calls play().
  vid.currentTime = 3.0;
  vid.dispatchEvent(new Event('ended'));
  assert.ok(Math.abs(vid.currentTime - 0.5) < 1e-6, `expected ended wrap to 0.5s, got ${vid.currentTime}`);
  assert.equal(playCalls, 2);
});
