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
