import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom, findAll} from './fake_dom.mjs';

installDom();

// Enhance FakeElement for SequencePlayer tests: media element methods, src reflection, querySelectorAll.
const baseCreateElement = document.createElement;
function installMediaDom() {
  document.createElement = (tag) => {
    const node = baseCreateElement(tag);
    node.matches = (selector) => {
      if (selector === 'video') return node.tagName === 'VIDEO';
      if (selector === 'audio') return node.tagName === 'AUDIO';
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
      node.playsInline = false;
      node.controls = false;
      node.preload = '';
      node.playCalls = 0;
      node.pauseCalls = 0;
      node.loadCalls = 0;
      node.srcHistory = [];
      Object.defineProperty(node, 'src', {
        configurable: true,
        get() { return this.getAttribute('src') ?? ''; },
        set(val) {
          this.setAttribute('src', val);
          this.srcHistory.push(val);
        },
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
}
installMediaDom();

// Deterministic rAF + performance.now harness for SequencePlayer tests.
let rafIdSeq = 0;
const rafQueue = new Map();
const cancelledRafIds = [];
let fakeNowMs = 1000;

globalThis.requestAnimationFrame = (cb) => {
  const id = ++rafIdSeq;
  rafQueue.set(id, cb);
  return id;
};
globalThis.cancelAnimationFrame = (id) => {
  cancelledRafIds.push(id);
  rafQueue.delete(id);
};
const realPerfNow = performance.now.bind(performance);
function useFakeClock(startMs = 1000) {
  fakeNowMs = startMs;
  performance.now = () => fakeNowMs;
  rafQueue.clear();
  cancelledRafIds.length = 0;
}
function restoreClock() {
  performance.now = realPerfNow;
  rafQueue.clear();
}
function stepRaf(deltaMs = 16) {
  fakeNowMs += deltaMs;
  const batch = [...rafQueue.entries()];
  rafQueue.clear();
  for (const [, cb] of batch) cb(fakeNowMs);
}

const {buildSequencePlaylist, hasPlayableSequence, findAudioWindow, SequencePlayer} = await import('../../web/h3c_sequence_player.mjs');

const viewUrl = (file) => `/view/${file.filename}${file.v ? `?v=${file.v}` : ''}`;

function makeStatusBox(id, filename, {frames = 48, stackFilename = null, width = 1280, height = 720, status = 'done'} = {}) {
  const item = {
    id,
    status,
    video: filename ? {file: {filename, subfolder: 'h3_sequences/seq', type: 'output'}, frames, fps: 24, width, height} : undefined,
  };
  if (stackFilename) {
    item.stack = {file: {filename: stackFilename, subfolder: 'h3_sequences/seq', type: 'output'}, frames, fps: 24};
  }
  return item;
}

// ============================================================================
// Part A: buildSequencePlaylist()
// ============================================================================

test('buildSequencePlaylist honors trim_in/trim_out and prefers entry.stack.file with sourceStartSec === 0', () => {
  const state = {
    version: 1,
    boxes: [
      // Clip 1: exact 72f, trimmed [12..60) -> 48f visible, unstacked -> sourceStartSec = 12/24 = 0.5, sourceEndSec = 60/24 = 2.5
      {id: 'a', frames: 72, exact: true, trim_in: 12, trim_out: 60},
      // Clip 2: exact 72f, trimmed [24..72) -> 48f visible, STACKED -> sourceStartSec = 0, sourceEndSec = 48/24 = 2.0
      {id: 'b', frames: 72, exact: true, trim_in: 24, trim_out: 72},
    ],
  };
  const status = {
    ok: true,
    boxes: [
      makeStatusBox('a', 'seg1.mp4', {frames: 72}),
      makeStatusBox('b', 'seg2.mp4', {frames: 72, stackFilename: 'seg2_stack.mp4'}),
    ],
  };

  const pl = buildSequencePlaylist(state, status, viewUrl);
  assert.equal(pl.mode, 'full');
  assert.equal(pl.renderedBoxes, 2);
  assert.equal(pl.totalBoxes, 2);
  assert.equal(pl.totalFrames, 96);
  assert.equal(pl.totalDuration, 4);
  assert.equal(pl.hasOverlapApprox, false);
  assert.equal(pl.hasPendingBridge, false);
  assert.equal(pl.replacesClipAudio, false);
  assert.equal(pl.segments.length, 2);

  assert.equal(pl.segments[0].id, 'box:a');
  assert.equal(pl.segments[0].kind, 'box');
  assert.equal(pl.segments[0].boxId, 'a');
  assert.equal(pl.segments[0].clipNumber, 1);
  assert.equal(pl.segments[0].url, '/view/seg1.mp4');
  assert.equal(pl.segments[0].sourceStartSec, 0.5);
  assert.equal(pl.segments[0].sourceEndSec, 2.5);
  assert.equal(pl.segments[0].outputStartSec, 0);
  assert.equal(pl.segments[0].outputEndSec, 2);
  assert.equal(pl.segments[0].timelineStartFrame, 0);
  assert.equal(pl.segments[0].timelineFrames, 48);
  assert.equal(pl.segments[0].movesTimeline, true);

  assert.equal(pl.segments[1].id, 'box:b');
  assert.equal(pl.segments[1].url, '/view/seg2_stack.mp4');
  assert.equal(pl.segments[1].sourceStartSec, 0);
  assert.equal(pl.segments[1].sourceEndSec, 2);
  assert.equal(pl.segments[1].outputStartSec, 2);
  assert.equal(pl.segments[1].outputEndSec, 4);
  assert.equal(pl.segments[1].timelineStartFrame, 48);
  assert.equal(pl.segments[1].timelineFrames, 48);
  assert.equal(pl.segments[1].movesTimeline, true);

  assert.deepEqual(pl.clock, [
    [0, 48, 0, 1],
    [48, 48, 48, 1],
  ]);
  assert.equal(typeof pl.key, 'string');
  assert.ok(pl.key.length > 0);
});

test('buildSequencePlaylist inserts FLF2VA/insert bridges with movesTimeline=false and flags pending bridges', () => {
  const state = {
    version: 1,
    boxes: [
      {id: 'a', frames: 48, exact: true},
      {id: 'b', frames: 48, exact: true, cut: true},
      {id: 'c', frames: 48, exact: true, cut: true},
    ],
    bridges: [
      {before: 'b', mode: 'flf2va', frames: 24},
      {before: 'c', mode: 'insert', frames: 12},
    ],
  };
  const status = {
    ok: true,
    boxes: [
      makeStatusBox('a', 'a.mp4'),
      makeStatusBox('b', 'b.mp4'),
      makeStatusBox('c', 'c.mp4'),
    ],
    bridges: [
      {box: 'b', mode: 'flf2va', status: 'done', video: {file: {filename: 'br_b.mp4'}, frames: 24, fps: 24}},
      {box: 'c', mode: 'insert', status: 'pending'},
    ],
  };

  const pl = buildSequencePlaylist(state, status, viewUrl);
  assert.equal(pl.mode, 'full');
  assert.equal(pl.hasPendingBridge, true);
  assert.equal(pl.segments.length, 4); // a, bridge:b, b, c (bridge:c skipped as pending)
  assert.deepEqual(pl.segments.map((s) => s.id), ['box:a', 'bridge:b', 'box:b', 'box:c']);

  const br = pl.segments[1];
  assert.equal(br.kind, 'bridge');
  assert.equal(br.boxId, 'b');
  assert.equal(br.url, '/view/br_b.mp4');
  assert.equal(br.sourceStartSec, 0);
  assert.equal(br.sourceEndSec, 1);
  assert.equal(br.outputStartSec, 2);
  assert.equal(br.outputEndSec, 3);
  assert.equal(br.timelineStartFrame, 48);
  assert.equal(br.movesTimeline, false);

  assert.equal(pl.segments[2].outputStartSec, 3);
  assert.equal(pl.segments[2].outputEndSec, 5);
  assert.equal(pl.segments[2].timelineStartFrame, 48);

  assert.equal(pl.totalFrames, 168); // 48 + 24 + 48 + 48
  assert.deepEqual(pl.clock, [
    [0, 48, 0, 1],
    [48, 24, 48, 0],
    [72, 48, 48, 1],
    [120, 48, 96, 1],
  ]);

  // Bypassed bridge is ignored and does NOT set hasPendingBridge.
  const bypassed = buildSequencePlaylist(
    {...state, bridges: [{before: 'c', mode: 'insert', frames: 12, bypass: true}]},
    {...status, bridges: [{box: 'c', mode: 'insert', status: 'pending', bypass: true}]},
    viewUrl,
  );
  assert.equal(bypassed.hasPendingBridge, false);
  assert.equal(bypassed.segments.length, 3);
});

test('buildSequencePlaylist trims and splices edit bridges (left/right) and falls back when unrendered', () => {
  const state = {
    version: 1,
    boxes: [
      {id: 'a', frames: 48, exact: true},
      {id: 'b', frames: 48, exact: true, cut: true},
    ],
    bridges: [
      {before: 'b', mode: 'edit', left: 12, right: 12},
    ],
  };
  const renderedStatus = {
    ok: true,
    boxes: [makeStatusBox('a', 'a.mp4'), makeStatusBox('b', 'b.mp4')],
    bridges: [{box: 'b', mode: 'edit', status: 'done', left: 12, right: 12, video: {file: {filename: 'edit_b.mp4'}, frames: 24, fps: 24}}],
  };

  const pl = buildSequencePlaylist(state, renderedStatus, viewUrl);
  assert.equal(pl.mode, 'full');
  assert.equal(pl.hasPendingBridge, false);
  assert.equal(pl.totalFrames, 96);
  assert.equal(pl.totalDuration, 4);
  assert.deepEqual(pl.segments.map((s) => s.id), ['box:a', 'bridge:b', 'box:b']);

  // Box A trimmed by left=12 (0.5s): 0..1.5s
  assert.equal(pl.segments[0].sourceStartSec, 0);
  assert.equal(pl.segments[0].sourceEndSec, 1.5);
  assert.equal(pl.segments[0].outputStartSec, 0);
  assert.equal(pl.segments[0].outputEndSec, 1.5);
  assert.equal(pl.segments[0].timelineStartFrame, 0);
  assert.equal(pl.segments[0].timelineFrames, 36);

  // Edit bridge covers seam-12 .. seam+12 (36..60): source 0..1s, output 1.5..2.5s, movesTimeline=true
  assert.equal(pl.segments[1].kind, 'bridge');
  assert.equal(pl.segments[1].url, '/view/edit_b.mp4');
  assert.equal(pl.segments[1].sourceStartSec, 0);
  assert.equal(pl.segments[1].sourceEndSec, 1);
  assert.equal(pl.segments[1].outputStartSec, 1.5);
  assert.equal(pl.segments[1].outputEndSec, 2.5);
  assert.equal(pl.segments[1].timelineStartFrame, 36);
  assert.equal(pl.segments[1].timelineFrames, 24);
  assert.equal(pl.segments[1].movesTimeline, true);

  // Box B advances sourceStartSec by right=12 (0.5s): source 0.5..2.0s, output 2.5..4.0s
  assert.equal(pl.segments[2].sourceStartSec, 0.5);
  assert.equal(pl.segments[2].sourceEndSec, 2);
  assert.equal(pl.segments[2].outputStartSec, 2.5);
  assert.equal(pl.segments[2].outputEndSec, 4);
  assert.equal(pl.segments[2].timelineStartFrame, 60);
  assert.equal(pl.segments[2].timelineFrames, 36);

  assert.deepEqual(pl.clock, [
    [0, 36, 0, 1],
    [36, 24, 36, 1],
    [60, 36, 60, 1],
  ]);

  // Unrendered edit bridge falls back to unmodified clips and flags hasPendingBridge.
  const unrenderedStatus = {
    ok: true,
    boxes: [makeStatusBox('a', 'a.mp4'), makeStatusBox('b', 'b.mp4')],
    bridges: [{box: 'b', mode: 'edit', status: 'pending', left: 12, right: 12}],
  };
  const fallback = buildSequencePlaylist(state, unrenderedStatus, viewUrl);
  assert.equal(fallback.hasPendingBridge, true);
  assert.equal(fallback.segments.length, 2);
  assert.equal(fallback.segments[0].sourceEndSec, 2);
  assert.equal(fallback.segments[1].sourceStartSec, 0);
});

test('buildSequencePlaylist applies loop_trim (-1 frame on final clip) and stops at contiguous rendered prefix', () => {
  const loopState = {
    version: 1,
    boxes: [
      {id: 'a', frames: 24, exact: true},
      {id: 'b', frames: 24, exact: true, loop_to_start: true},
    ],
  };
  const fullStatus = {
    ok: true,
    boxes: [makeStatusBox('a', 'a.mp4', {frames: 24}), makeStatusBox('b', 'b.mp4', {frames: 24})],
  };
  const fullPl = buildSequencePlaylist(loopState, fullStatus, viewUrl);
  assert.equal(fullPl.mode, 'full');
  assert.equal(fullPl.totalFrames, 47);
  assert.ok(Math.abs(fullPl.segments[1].sourceEndSec - 23 / 24) < 1e-6);
  assert.ok(Math.abs(fullPl.segments[1].outputEndSec - 47 / 24) < 1e-6);
  assert.deepEqual(fullPl.clock, [
    [0, 24, 0, 1],
    [24, 23, 24, 1],
  ]);

  // Prefix stop: clip 1 rendered, clip 2 missing, clip 3 rendered -> mode 'so_far' with only clip 1, no loop_trim.
  const threeState = {
    version: 1,
    boxes: [
      {id: 'a', frames: 24, exact: true},
      {id: 'b', frames: 24, exact: true},
      {id: 'c', frames: 24, exact: true, loop_to_start: true},
    ],
  };
  const partialStatus = {
    ok: true,
    boxes: [
      makeStatusBox('a', 'a.mp4', {frames: 24}),
      {id: 'b', status: 'pending'},
      makeStatusBox('c', 'c.mp4', {frames: 24}),
    ],
  };
  const soFarPl = buildSequencePlaylist(threeState, partialStatus, viewUrl);
  assert.equal(soFarPl.mode, 'so_far');
  assert.equal(soFarPl.renderedBoxes, 1);
  assert.equal(soFarPl.totalBoxes, 3);
  assert.equal(soFarPl.segments.length, 1);
  assert.equal(soFarPl.totalFrames, 24);

  // Clip 1 missing -> mode 'none'
  const nonePl = buildSequencePlaylist(threeState, {
    ok: true,
    boxes: [{id: 'a', status: 'pending'}, makeStatusBox('b', 'b.mp4', {frames: 24}), {id: 'c', status: 'pending'}],
  }, viewUrl);
  assert.equal(nonePl.mode, 'none');
  assert.equal(nonePl.segments.length, 0);
  assert.equal(nonePl.renderedBoxes, 0);
});

test('buildSequencePlaylist emits synthetic gap segments on multi-track visibleSpans and flags hasOverlapApprox', () => {
  const state = {
    version: 1,
    tracks: [
      {id: 'v1', type: 'video', name: 'Video 1'},
      {id: 'v2', type: 'video', name: 'Video 2'},
    ],
    boxes: [
      // Track 1: [0..48), Track 2 gap [48..72), Track 1: [72..120), Track 2 overlap [96..144)
      {id: 'a', frames: 48, exact: true, track: 'v1', start: 0},
      {id: 'b', frames: 48, exact: true, track: 'v1', start: 72},
      {id: 'c', frames: 48, exact: true, track: 'v2', start: 96},
    ],
    overlap_switches: [
      {id: 'sw1', from: 'b', to: 'c', at: 108, fade: 6, sound: 'screen'},
    ],
  };
  const status = {
    ok: true,
    boxes: [
      makeStatusBox('a', 'a.mp4', {frames: 48}),
      makeStatusBox('b', 'b.mp4', {frames: 48}),
      makeStatusBox('c', 'c.mp4', {frames: 48}),
    ],
  };
  const pl = buildSequencePlaylist(state, status, viewUrl);
  assert.equal(pl.mode, 'full');
  assert.equal(pl.renderedBoxes, 3);
  assert.equal(pl.totalBoxes, 3);
  assert.equal(pl.hasOverlapApprox, true);

  // Expected visibleSpans: [0..48) a, [48..72) gap, [72..108) b, [108..144) c (offset 12f inside c!)
  assert.equal(pl.segments.length, 4);
  assert.equal(pl.segments[0].kind, 'box');
  assert.equal(pl.segments[0].boxId, 'a');
  assert.equal(pl.segments[1].kind, 'gap');
  assert.equal(pl.segments[1].url, null);
  assert.equal(pl.segments[1].outputStartSec, 2);
  assert.equal(pl.segments[1].outputEndSec, 3);
  assert.equal(pl.segments[1].movesTimeline, true);

  // Clip b plays [72..108) -> source 0..1.5s
  assert.equal(pl.segments[2].boxId, 'b');
  assert.equal(pl.segments[2].sourceStartSec, 0);
  assert.equal(pl.segments[2].sourceEndSec, 1.5);
  // Clip c starts at frame 96, becomes visible at frame 108 -> offset 12f = 0.5s..2.0s
  assert.equal(pl.segments[3].boxId, 'c');
  assert.equal(pl.segments[3].sourceStartSec, 0.5);
  assert.equal(pl.segments[3].sourceEndSec, 2);
  assert.equal(pl.totalFrames, 144);

  // Hard cut (fade: 0) does NOT flag hasOverlapApprox.
  const hardCut = buildSequencePlaylist(
    {...state, overlap_switches: [{id: 'sw1', from: 'b', to: 'c', at: 108, fade: 0, sound: 'screen'}]},
    status,
    viewUrl,
  );
  assert.equal(hardCut.hasOverlapApprox, false);
});

test('buildSequencePlaylist resolves in_full_video soundtracks from status.soundtrack_files with clip.file fallback', () => {
  const state = {
    version: 1,
    boxes: [
      {id: 'a', frames: 48, exact: true},
      {id: 'b', frames: 48, exact: true, cut: true},
    ],
    bridges: [{before: 'b', mode: 'insert', frames: 24}],
    audio_clips: [
      // Wired soundtrack (no clip.file on timeline JSON; resolved via status.soundtrack_files)
      {slot: 'audio1', start: 0, source_start: 1.5, duration: 10, in_full_video: true},
      // Uploaded soundtrack fallback (not in status.soundtrack_files)
      {slot: 'audio2', start: 2, source_start: 0, duration: 4, in_full_video: true, file: {filename: 'up.wav', subfolder: '', type: 'input'}},
      // Not marked in_full_video -> ignored
      {slot: 'audio3', start: 0, source_start: 0, duration: 4, in_full_video: false, file: {filename: 'ref.wav', subfolder: '', type: 'input'}},
    ],
  };
  const status = {
    ok: true,
    boxes: [makeStatusBox('a', 'a.mp4'), makeStatusBox('b', 'b.mp4')],
    bridges: [{box: 'b', mode: 'insert', status: 'done', video: {file: {filename: 'br.mp4'}, frames: 24, fps: 24}}],
    soundtrack_files: {
      audio1: {filename: 'wired_snap.flac', subfolder: 'h3_sequences/seq', type: 'output'},
    },
  };

  const pl = buildSequencePlaylist(state, status, viewUrl);
  assert.equal(pl.replacesClipAudio, true);
  assert.equal(pl.totalDuration, 5); // 2s + 1s bridge + 2s
  assert.equal(pl.audioTracks.length, 2);

  assert.equal(pl.audioTracks[0].slot, 'audio1');
  assert.equal(pl.audioTracks[0].url, '/view/wired_snap.flac');
  assert.deepEqual(pl.audioTracks[0].windows, [
    {outputStartSec: 0, outputEndSec: 2, sourceStartSec: 1.5},
    {outputStartSec: 3, outputEndSec: 5, sourceStartSec: 3.5},
  ]);

  // audio2 started at timeline 2s (start of box b), shifted by 1s bridge to output 3s..5s.
  assert.equal(pl.audioTracks[1].slot, 'audio2');
  assert.equal(pl.audioTracks[1].url, '/view/up.wav');
  assert.deepEqual(pl.audioTracks[1].windows, [
    {outputStartSec: 3, outputEndSec: 5, sourceStartSec: 0},
  ]);

  // With through_bridges: true, audio1 plays straight through the 1s inserted bridge.
  const throughPl = buildSequencePlaylist({
    ...state,
    requires: ['audio-through-bridges-1'],
    audio_clips: [
      {...state.audio_clips[0], through_bridges: true},
      ...state.audio_clips.slice(1),
    ],
  }, status, viewUrl);
  assert.deepEqual(throughPl.audioTracks[0].windows, [
    {outputStartSec: 0, outputEndSec: 5, sourceStartSec: 1.5},
  ]);
});

// ============================================================================
// Part B: SequencePlayer
// ============================================================================

test('SequencePlayer mounts at most 2 <video> elements for 25 clips, sets width/height, and gates standby preload', () => {
  useFakeClock(1000);
  try {
    const boxes = Array.from({length: 25}, (_, i) => ({id: `b${i}`, frames: 120, exact: true})); // 5s each
    const status = {ok: true, boxes: boxes.map((b, i) => makeStatusBox(b.id, `clip_${i}.mp4`, {frames: 120}))};
    const pl = buildSequencePlaylist({version: 1, boxes}, status, viewUrl);

    const player = new SequencePlayer(pl, {width: 1344, height: 768});
    assert.equal(player.dataset.view, 'full');
    assert.equal(player.root.dataset.view, 'full');
    assert.equal(player.duration, 125);
    assert.equal(player.paused, true);

    const videos = player.root.querySelectorAll('video');
    assert.equal(videos.length, 2, 'must strictly mount at most 2 <video> elements');
    for (const v of videos) {
      assert.equal(v.getAttribute('width'), '1344');
      assert.equal(v.getAttribute('height'), '768');
      assert.equal(v.playsInline, true);
      assert.equal(v.controls, false);
    }

    // Active slot loaded clip_0; standby MUST stay empty while active readyState < 2 and remaining > 2.5s!
    const [slot0, slot1] = videos;
    assert.equal(slot0.getAttribute('src'), '/view/clip_0.mp4');
    assert.equal(slot1.getAttribute('src'), null, 'standby must stay empty until active is ready or remaining <= 2.5s');

    // Once active slot reaches readyState >= 2, standby preloads ONLY activeIndex + 1 (clip_1), muted & paused.
    slot0.readyState = 2;
    slot0.fire('loadeddata');
    assert.equal(slot1.getAttribute('src'), '/view/clip_1.mp4');
    assert.equal(slot1.muted, true);
    assert.equal(slot1.paused, true);

    // 1-segment playlist: standby stays empty even after active reaches readyState 4.
    const singlePl = buildSequencePlaylist(
      {version: 1, boxes: [{id: 'only', frames: 48, exact: true}]},
      {ok: true, boxes: [makeStatusBox('only', 'only.mp4', {frames: 48})]},
      viewUrl,
    );
    const singlePlayer = new SequencePlayer(singlePl);
    const [sv0, sv1] = singlePlayer.root.querySelectorAll('video');
    sv0.readyState = 4;
    sv0.fire('loadeddata');
    assert.equal(sv0.getAttribute('src'), '/view/only.mp4');
    assert.equal(sv1.getAttribute('src'), null, 'standby must stay empty on 1-segment playlist');

    player.destroy();
    singlePlayer.destroy();
  } finally {
    restoreClock();
  }
});

test('SequencePlayer advances seamlessly across segment boundaries and gap timers, firing callbacks', () => {
  useFakeClock(5000);
  try {
    const state = {
      version: 1,
      tracks: [{id: 'v1', type: 'video', name: 'Video 1'}],
      boxes: [
        {id: 'a', frames: 48, exact: true, track: 'v1', start: 0},   // 0..2s
        {id: 'b', frames: 48, exact: true, track: 'v1', start: 72},  // 3..5s (gap 2..3s)
      ],
    };
    const status = {
      ok: true,
      boxes: [makeStatusBox('a', 'a.mp4', {frames: 48}), makeStatusBox('b', 'b.mp4', {frames: 48})],
    };
    const pl = buildSequencePlaylist(state, status, viewUrl);

    const times = [];
    const playStates = [];
    let endedCount = 0;
    const player = new SequencePlayer(pl, {
      onTimeUpdate: (t) => times.push(t),
      onPlayStateChange: (p) => playStates.push(p),
      onEnded: () => { endedCount += 1; },
    });

    const [slot0, slot1] = player.root.querySelectorAll('video');
    slot0.readyState = 4;
    slot0.fire('loadeddata');

    player.play();
    assert.equal(player.paused, false);
    assert.deepEqual(playStates, [true]);

    // Advance near end of clip A (sourceEndSec = 2.0) -> enters gap segment [2..3s].
    slot0.currentTime = 1.99;
    stepRaf(16);
    assert.ok(player.currentTime >= 2 && player.currentTime <= 3, `expected in gap, got ${player.currentTime}`);
    // Standby should preload clip B during the gap!
    assert.equal(slot1.getAttribute('src'), '/view/b.mp4');

    // Advance gap timer by 500ms -> outputTime ~ 2.5s.
    stepRaf(500);
    assert.ok(Math.abs(player.currentTime - 2.5) < 0.05, `expected ~2.5s in gap, got ${player.currentTime}`);

    // Advance another 550ms -> exits gap into clip B (active swaps to slot1, playing!).
    stepRaf(550);
    assert.equal(player.paused, false);
    assert.equal(slot1.paused, false, 'clip B slot must be playing after gap');
    assert.equal(slot1.classList.contains('h3csp-active'), true);

    // Reach end of clip B (sourceEndSec = 2.0) -> stops and fires onEnded.
    slot1.currentTime = 1.99;
    stepRaf(16);
    assert.equal(player.paused, true);
    assert.equal(endedCount, 1);
    assert.equal(player.currentTime, 5);
    assert.ok(times.length > 0);

    player.destroy();
  } finally {
    restoreClock();
  }
});

test('SequencePlayer mutes <video> elements when replacesClipAudio is true and syncs <audio> windows', () => {
  useFakeClock(2000);
  try {
    const state = {
      version: 1,
      boxes: [
        {id: 'a', frames: 48, exact: true}, // 0..2s
        {id: 'b', frames: 48, exact: true}, // 2..4s
      ],
      audio_clips: [
        {slot: 'audio1', start: 1, source_start: 5, duration: 2, in_full_video: true},
      ],
    };
    const status = {
      ok: true,
      boxes: [makeStatusBox('a', 'a.mp4'), makeStatusBox('b', 'b.mp4')],
      soundtrack_files: {audio1: {filename: 'ost.flac', subfolder: '', type: 'output'}},
    };
    const pl = buildSequencePlaylist(state, status, viewUrl);
    const player = new SequencePlayer(pl);

    const [v0, v1] = player.root.querySelectorAll('video');
    const audios = player.root.querySelectorAll('audio');
    assert.equal(audios.length, 1);
    const audioEl = audios[0];
    audioEl.readyState = 4;
    assert.equal(audioEl.getAttribute('src'), '/view/ost.flac');

    // Unmuted player with soundtrack MUST still keep BOTH <video> slots muted!
    player.muted = false;
    assert.equal(v0.muted, true);
    assert.equal(v1.muted, true);
    assert.equal(audioEl.muted, false);

    // Play at t = 0.5s (before window [1..3s]) -> audio paused.
    player.seek(0.5);
    player.play();
    assert.equal(audioEl.paused, true);

    // Seek inside window [1..3s] at t = 1.5s -> expected audio source time = 5 + (1.5 - 1) = 5.5s.
    player.seek(1.5);
    assert.equal(audioEl.paused, false);
    assert.ok(Math.abs(audioEl.currentTime - 5.5) < 1e-6);

    // Drift correction (> 0.12s) during rAF tick (after >= 100ms throttle).
    v0.currentTime = 1.7;
    audioEl.currentTime = 5.0; // drifted by 0.7s
    stepRaf(120);
    assert.ok(Math.abs(audioEl.currentTime - 5.7) < 1e-6);

    // Mute player -> mutes audioEl too; unmute -> unmutes audioEl while keeping <video> muted.
    player.muted = true;
    assert.equal(audioEl.muted, true);
    assert.equal(v0.muted, true);
    player.muted = false;
    assert.equal(audioEl.muted, false);
    assert.equal(v0.muted, true);

    // Pause -> pauses audioEl.
    player.pause();
    assert.equal(audioEl.paused, true);

    player.destroy();
  } finally {
    restoreClock();
  }
});

test('SequencePlayer handles playRegion({start, end, loop}) across a clip boundary', () => {
  useFakeClock(3000);
  try {
    const state = {
      version: 1,
      boxes: [
        {id: 'a', frames: 48, exact: true}, // 0..2s
        {id: 'b', frames: 48, exact: true}, // 2..4s
      ],
    };
    const status = {ok: true, boxes: [makeStatusBox('a', 'a.mp4'), makeStatusBox('b', 'b.mp4')]};
    const pl = buildSequencePlaylist(state, status, viewUrl);
    const player = new SequencePlayer(pl);
    const [v0, v1] = player.root.querySelectorAll('video');
    v0.readyState = 4;
    v0.fire('loadeddata');

    // Region spans clip A (1.5s) -> clip B (2.5s), looping.
    player.playRegion({start: 1.5, end: 2.5, loop: true});
    assert.equal(player.paused, false);
    assert.ok(Math.abs(player.currentTime - 1.5) < 1e-6);
    assert.equal(v0.classList.contains('h3csp-active'), true);

    // Cross boundary into clip B (v1 becomes active).
    v0.currentTime = 1.99;
    stepRaf(16);
    assert.equal(v1.classList.contains('h3csp-active'), true);
    assert.equal(player.paused, false);

    // Reach region end at 2.5s (0.5s into clip B) -> loops back to 1.5s in clip A!
    v1.currentTime = 0.52;
    stepRaf(16);
    assert.equal(player.paused, false);
    assert.ok(Math.abs(player.currentTime - 1.5) < 0.02);

    // Non-looping region stops cleanly at end.
    player.playRegion({start: 2.2, end: 2.8, loop: false});
    const active = player.root.querySelectorAll('video').find((v) => v.classList.contains('h3csp-active'));
    active.currentTime = 0.81;
    stepRaf(16);
    assert.equal(player.paused, true);
    assert.ok(Math.abs(player.currentTime - 2.8) < 0.02);

    player.destroy();
  } finally {
    restoreClock();
  }
});

test('SequencePlayer updatePlaylist appends newly rendered clips without resetting currentTime or reloading active slot', () => {
  useFakeClock(4000);
  try {
    const boxes = [
      {id: 'a', frames: 48, exact: true},
      {id: 'b', frames: 48, exact: true},
    ];
    const pl1 = buildSequencePlaylist(
      {version: 1, boxes},
      {ok: true, boxes: [makeStatusBox('a', 'a.mp4'), {id: 'b', status: 'pending'}]},
      viewUrl,
    );
    assert.equal(pl1.mode, 'so_far');
    assert.equal(pl1.segments.length, 1);

    const player = new SequencePlayer(pl1);
    const [v0, v1] = player.root.querySelectorAll('video');
    v0.readyState = 4;
    v0.fire('loadeddata');
    player.seek(1.1);
    player.play();
    const srcCountBefore = v0.srcHistory.length;

    // Clip B finishes rendering -> updatePlaylist extends playlist to 4s without interrupting clip A.
    const pl2 = buildSequencePlaylist(
      {version: 1, boxes},
      {ok: true, boxes: [makeStatusBox('a', 'a.mp4'), makeStatusBox('b', 'b.mp4')]},
      viewUrl,
    );
    assert.equal(pl2.mode, 'full');
    player.updatePlaylist(pl2);

    assert.equal(player.duration, 4);
    assert.ok(Math.abs(player.currentTime - 1.1) < 1e-6, 'currentTime must not reset on append');
    assert.equal(player.paused, false, 'playback must continue uninterrupted');
    assert.equal(v0.srcHistory.length, srcCountBefore, 'active video must not reload on append');
    assert.equal(v1.getAttribute('src'), '/view/b.mp4', 'newly appended next clip should preload into standby');

    player.destroy();
  } finally {
    restoreClock();
  }
});

test('SequencePlayer release() cancels rAF and pauses + strips src + calls load() on BOTH video slots and all audio elements', () => {
  useFakeClock(6000);
  try {
    const state = {
      version: 1,
      boxes: [
        {id: 'a', frames: 48, exact: true},
        {id: 'b', frames: 48, exact: true},
      ],
      audio_clips: [
        {slot: 'audio1', start: 0, source_start: 0, duration: 4, in_full_video: true, file: {filename: 'ost.wav', subfolder: '', type: 'input'}},
      ],
    };
    const status = {ok: true, boxes: [makeStatusBox('a', 'a.mp4'), makeStatusBox('b', 'b.mp4')]};
    const pl = buildSequencePlaylist(state, status, viewUrl);

    const player = new SequencePlayer(pl);
    const [v0, v1] = player.root.querySelectorAll('video');
    const [audioEl] = player.root.querySelectorAll('audio');
    v0.readyState = 4;
    v0.fire('loadeddata'); // populates standby v1 with b.mp4
    player.play();

    assert.equal(v0.getAttribute('src'), '/view/a.mp4');
    assert.equal(v1.getAttribute('src'), '/view/b.mp4');
    assert.equal(audioEl.getAttribute('src'), '/view/ost.wav');
    assert.ok(rafQueue.size > 0, 'rAF loop should be scheduled while playing');

    const v0LoadsBefore = v0.loadCalls;
    const v1LoadsBefore = v1.loadCalls;
    const aLoadsBefore = audioEl.loadCalls;

    player.release();

    assert.equal(player.paused, true);
    assert.equal(rafQueue.size, 0, 'rAF must be cancelled on release');
    assert.ok(cancelledRafIds.length > 0, 'cancelAnimationFrame must be called');

    for (const [label, el, prevLoads] of [['v0', v0, v0LoadsBefore], ['v1', v1, v1LoadsBefore], ['audio', audioEl, aLoadsBefore]]) {
      assert.equal(el.paused, true, `${label} must be paused`);
      assert.equal(el.getAttribute('src'), null, `${label} must have src attribute removed`);
      assert.ok(el.loadCalls > prevLoads, `${label} must call .load() to release Windows file handles`);
    }

    // Resuming after release() cleanly reloads media and soundtrack audio without throwing.
    const playPromise = player.play();
    assert.equal(typeof playPromise?.then, 'function', 'play() should return a Promise like HTMLMediaElement');
    assert.equal(player.paused, false);
    assert.equal(player.root.querySelectorAll('audio').length, 1);
    player.destroy();
  } finally {
    restoreClock();
  }
});

test('SequencePlayer edge cases: remaining <= 2.5s preload gate, loop wrap, pre-metadata seek, active take swap, and reference_replacements fallback', () => {
  useFakeClock(7000);
  try {
    // 1. remaining <= 2.5s gate triggers standby preload even when readyState is still 0.
    const twoBoxes = [{id: 'a', frames: 120, exact: true}, {id: 'b', frames: 120, exact: true}]; // 5s each
    const pl = buildSequencePlaylist(
      {version: 1, boxes: twoBoxes},
      {ok: true, boxes: [makeStatusBox('a', 'a.mp4', {frames: 120}), makeStatusBox('b', 'b.mp4', {frames: 120})]},
      viewUrl,
    );
    const player = new SequencePlayer(pl, {loop: true});
    const [v0, v1] = player.root.querySelectorAll('video');
    assert.equal(v1.getAttribute('src'), null);

    // Seeking before loadedmetadata updates pending seek so loadedmetadata never snaps back to 0.
    player.seek(3.0); // remaining = 2.0s <= 2.5s -> standby preloads b.mp4!
    assert.equal(v1.getAttribute('src'), '/view/b.mp4');
    v0.fire('loadedmetadata');
    assert.ok(Math.abs(v0.currentTime - 3.0) < 1e-6, 'loadedmetadata must honor latest seek');

    // 2. Seamless loop wrap from last segment back to segment 0 via preloaded standby slot.
    player.play();
    v0.currentTime = 4.99;
    stepRaf(16); // advances to segment 1 (b.mp4 on v1)
    assert.equal(v1.classList.contains('h3csp-active'), true);
    v1.readyState = 4;
    v1.fire('loadeddata'); // loop=true -> preloads segment 0 (a.mp4) into standby v0!
    assert.equal(v0.getAttribute('src'), '/view/a.mp4');
    v1.currentTime = 4.99;
    stepRaf(16); // loops seamlessly back to segment 0 on v0!
    assert.equal(player.paused, false);
    assert.equal(v0.classList.contains('h3csp-active'), true);
    assert.ok(player.currentTime < 0.1);

    // 3. updatePlaylist when active segment's take changes preserves currentTime and playing state.
    player.seek(1.25);
    const swappedPl = buildSequencePlaylist(
      {version: 1, boxes: twoBoxes},
      {ok: true, boxes: [makeStatusBox('a', 'a_v2.mp4', {frames: 120}), makeStatusBox('b', 'b.mp4', {frames: 120})]},
      viewUrl,
    );
    player.updatePlaylist(swappedPl);
    assert.equal(player.paused, false);
    assert.ok(Math.abs(player.currentTime - 1.25) < 1e-6);
    const active = player.root.querySelectorAll('video').find((v) => v.classList.contains('h3csp-active'));
    assert.equal(active.getAttribute('src'), '/view/a_v2.mp4');

    // 4. Offline reference_replacements fallback: wired replacement without status.soundtrack_files does not play stale clip.file;
    // file replacement resolves to replacement.file.
    const replacedPl = buildSequencePlaylist(
      {
        version: 1,
        boxes: [{id: 'a', frames: 48, exact: true}],
        audio_clips: [
          {slot: 'audio4', start: 0, source_start: 0, duration: 2, in_full_video: true, file: {filename: 'stale.wav', subfolder: '', type: 'input'}},
          {slot: 'audio5', start: 0, source_start: 0, duration: 2, in_full_video: true, file: {filename: 'orig5.wav', subfolder: '', type: 'input'}},
        ],
        reference_replacements: {
          audio4: {source: 'audio1'},
          audio5: {file: {filename: 'rep5.wav', subfolder: '', type: 'input'}},
        },
      },
      {ok: true, boxes: [makeStatusBox('a', 'a.mp4')]},
      viewUrl,
    );
    assert.equal(replacedPl.replacesClipAudio, true);
    assert.deepEqual(replacedPl.audioTracks.map((t) => [t.slot, t.url]), [['audio5', '/view/rep5.wav']]);

    player.destroy();
  } finally {
    restoreClock();
  }
});

// Helper: make a fake <video> behave like Chromium before loadedmetadata
// (changing src resets readyState=0 & currentTime=0; setting currentTime while readyState===0 is ignored).
function makeChromiumStrictVideo(video) {
  let internalTime = video.currentTime || 0;
  Object.defineProperty(video, 'currentTime', {
    configurable: true,
    get() { return internalTime; },
    set(val) {
      if ((this.readyState ?? 0) === 0) return;
      internalTime = val;
    },
  });
  Object.defineProperty(video, 'src', {
    configurable: true,
    get() { return this.getAttribute('src') ?? ''; },
    set(val) {
      this.setAttribute('src', val);
      this.srcHistory.push(val);
      this.readyState = 0;
      internalTime = 0;
    },
  });
}

test('Fix #1: _swapToStandby preserves pre-metadata seek when standby has readyState === 0', () => {
  useFakeClock(8000);
  try {
    const state = {
      version: 1,
      boxes: [
        {id: 'a', frames: 48, exact: true},                                // 0..2s
        {id: 'b', frames: 72, exact: true, trim_in: 24, trim_out: 72},     // source 1..3s, output 2..4s
      ],
    };
    const status = {
      ok: true,
      boxes: [makeStatusBox('a', 'a.mp4', {frames: 48}), makeStatusBox('b', 'b.mp4', {frames: 72})],
    };
    const pl = buildSequencePlaylist(state, status, viewUrl);
    const player = new SequencePlayer(pl);
    const [v0, v1] = player.root.querySelectorAll('video');
    makeChromiumStrictVideo(v0);
    makeChromiumStrictVideo(v1);

    // Clip 1 becomes ready -> standby v1 starts preloading b.mp4 with readyState === 0.
    v0.readyState = 4;
    v0.fire('loadeddata');
    assert.equal(v1.getAttribute('src'), '/view/b.mp4');
    assert.equal(v1.readyState, 0);
    assert.equal(v1.currentTime, 0);

    // Advance Clip 1 to its end -> swaps to v1 BEFORE loadedmetadata has fired on v1.
    player.play();
    v0.currentTime = 1.99;
    stepRaf(16);
    assert.equal(v1.classList.contains('h3csp-active'), true);
    assert.equal(v1.currentTime, 0, 'strict Chromium ignores currentTime before loadedmetadata');

    // Now loadedmetadata fires on v1 -> must seek to seg.sourceStartSec (1.0), NOT stay at 0.0!
    v1.readyState = 1;
    v1.fire('loadedmetadata');
    assert.ok(Math.abs(v1.currentTime - 1.0) < 1e-6, `expected 1.0 after loadedmetadata, got ${v1.currentTime}`);

    // Also verify seeking directly into middle of a preloaded-but-readyState-0 standby slot (t=2.5 -> source 1.5).
    player.seek(0.5);
    const curActive = player.root.querySelectorAll('video').find((v) => v.classList.contains('h3csp-active'));
    const curStandby = player.root.querySelectorAll('video').find((v) => v.classList.contains('h3csp-standby'));
    curActive.readyState = 4;
    curActive.fire('loadeddata');
    assert.equal(curStandby.getAttribute('src'), '/view/b.mp4');
    assert.equal(curStandby.readyState, 0);
    player.seek(2.5); // swaps to curStandby at localOffset=0.5 -> targetSourceSec=1.5 while readyState===0
    assert.equal(curStandby.classList.contains('h3csp-active'), true);
    curStandby.readyState = 1;
    curStandby.fire('loadedmetadata');
    assert.ok(Math.abs(curStandby.currentTime - 1.5) < 1e-6, `expected 1.5 after loadedmetadata, got ${curStandby.currentTime}`);

    player.destroy();
  } finally {
    restoreClock();
  }
});

test('Fix #2: _tick holds _outputTime and skips atSegEnd while active video awaits loadedmetadata', () => {
  useFakeClock(9000);
  try {
    const state = {
      version: 1,
      boxes: [
        {id: 'a', frames: 48, exact: true}, // 0..2s
        {id: 'b', frames: 48, exact: true}, // 2..4s
      ],
      audio_clips: [
        {slot: 'audio1', start: 0, source_start: 0, duration: 4, in_full_video: true, file: {filename: 'ost.wav', subfolder: '', type: 'input'}},
      ],
    };
    const status = {
      ok: true,
      boxes: [makeStatusBox('a', 'a.mp4', {frames: 48}), makeStatusBox('b', 'b.mp4', {frames: 48})],
    };
    const pl = buildSequencePlaylist(state, status, viewUrl);
    const updates = [];
    const player = new SequencePlayer(pl, {onTimeUpdate: (t) => updates.push(t)});
    const [v0, v1] = player.root.querySelectorAll('video');
    const [audioEl] = player.root.querySelectorAll('audio');
    makeChromiumStrictVideo(v0);
    makeChromiumStrictVideo(v1);

    // Cross-clip seek directly to t=3.0 (1.0s into Clip 2, targetSourceSec=1.0) on strict Chromium video (readyState=0).
    player.seek(3.0);
    player.play();
    const active = player.root.querySelectorAll('video').find((v) => v.classList.contains('h3csp-active'));
    assert.equal(active.getAttribute('src'), '/view/b.mp4');
    assert.equal(active.readyState, 0);
    assert.equal(active.currentTime, 0);
    assert.ok(Math.abs(audioEl.currentTime - 3.0) < 1e-6);

    // First: normal async load (ended === false, readyState === 0, currentTime === 0) must hold _outputTime at 3.0.
    updates.length = 0;
    stepRaf(120);
    assert.equal(player.paused, false);
    assert.ok(Math.abs(player.currentTime - 3.0) < 1e-6, `expected held outputTime 3.0, got ${player.currentTime}`);
    assert.ok(Math.abs(audioEl.currentTime - 3.0) < 1e-6, `audio must not jump backwards, got ${audioEl.currentTime}`);
    assert.equal(updates.some((t) => t < 2.5), false, 'must not emit bogus backwards onTimeUpdate');

    // Second: stale ended flag while readyState is still 0 must NOT prematurely trigger atSegEnd.
    active.ended = true;
    stepRaf(120);
    assert.equal(player.paused, false, 'must not end/advance while awaiting loadedmetadata');
    assert.ok(Math.abs(player.currentTime - 3.0) < 1e-6, `expected held outputTime 3.0, got ${player.currentTime}`);

    // Once metadata loads, pending seek applies and normal rAF playback resumes smoothly.
    active.ended = false;
    active.readyState = 1;
    active.fire('loadedmetadata');
    assert.ok(Math.abs(active.currentTime - 1.0) < 1e-6);
    active.currentTime = 1.25;
    stepRaf(16);
    assert.ok(Math.abs(player.currentTime - 3.25) < 1e-6);

    player.destroy();
  } finally {
    restoreClock();
  }
});

test('Fix #3: onEnded between rAF ticks respects playRegion ending at a clip boundary without overshooting', () => {
  useFakeClock(10000);
  try {
    const state = {
      version: 1,
      boxes: [
        {id: 'a', frames: 48, exact: true}, // 0..2s
        {id: 'b', frames: 48, exact: true}, // 2..4s
      ],
    };
    const status = {
      ok: true,
      boxes: [makeStatusBox('a', 'a.mp4', {frames: 48}), makeStatusBox('b', 'b.mp4', {frames: 48})],
    };
    const pl = buildSequencePlaylist(state, status, viewUrl);
    const player = new SequencePlayer(pl);
    const [v0, v1] = player.root.querySelectorAll('video');
    v0.readyState = 4;
    v0.fire('loadeddata');

    // Non-looping region ending exactly at Clip 1 boundary (2.0s).
    player.playRegion({start: 0.5, end: 2.0, loop: false});
    v0.currentTime = 1.9;
    stepRaf(16); // _outputTime is 1.9 (< 2.0 - 0.025)
    assert.ok(Math.abs(player.currentTime - 1.9) < 1e-6);

    // Active video fires 'ended' between rAF ticks -> must stop at 2.0 on Clip 1, NOT advance to Clip 2!
    v0.fire('ended');
    assert.equal(player.paused, true, 'non-looping region ending at clip boundary must pause');
    assert.ok(Math.abs(player.currentTime - 2.0) < 1e-6, `expected 2.0, got ${player.currentTime}`);
    assert.equal(v0.classList.contains('h3csp-active'), true, 'must not overshoot into Clip 2');
    assert.equal(v1.paused, true);

    // Looping region ending exactly at Clip 1 boundary (2.0s).
    player.playRegion({start: 0.5, end: 2.0, loop: true});
    v0.currentTime = 1.9;
    stepRaf(16);
    v0.fire('ended');
    assert.equal(player.paused, false, 'looping region ending at clip boundary must keep playing');
    assert.ok(Math.abs(player.currentTime - 0.5) < 1e-6, `expected loop back to 0.5, got ${player.currentTime}`);
    assert.equal(v0.classList.contains('h3csp-active'), true, 'must stay in Clip 1 instead of overshooting to Clip 2');

    player.destroy();
  } finally {
    restoreClock();
  }
});

test('Fix #4: buildSequencePlaylist treats status="missing" imported clips as unplayable and stops contiguous prefix', () => {
  const state = {
    version: 1,
    boxes: [
      {id: 'a', frames: 48, exact: true},
      {id: 'b', frames: 48, exact: true, imported: true},
      {id: 'c', frames: 48, exact: true},
    ],
  };
  const statusWithMissingSecond = {
    ok: true,
    boxes: [
      makeStatusBox('a', 'a.mp4', {frames: 48}),
      makeStatusBox('b', 'deleted_import.mp4', {frames: 48, status: 'missing'}),
      makeStatusBox('c', 'c.mp4', {frames: 48}),
    ],
  };
  const pl = buildSequencePlaylist(state, statusWithMissingSecond, viewUrl);
  assert.equal(pl.mode, 'so_far');
  assert.equal(pl.renderedBoxes, 1);
  assert.equal(pl.totalBoxes, 3);
  assert.deepEqual(pl.segments.map((s) => s.id), ['box:a']);

  // Missing first clip (even with stack & video descriptors present) yields mode='none'.
  const statusWithMissingFirst = {
    ok: true,
    boxes: [
      makeStatusBox('a', 'deleted_first.mp4', {frames: 48, stackFilename: 'stack_a.mp4', status: 'missing'}),
      makeStatusBox('b', 'b.mp4', {frames: 48}),
      makeStatusBox('c', 'c.mp4', {frames: 48}),
    ],
  };
  const plNone = buildSequencePlaylist(state, statusWithMissingFirst, viewUrl);
  assert.equal(plNone.mode, 'none');
  assert.equal(plNone.renderedBoxes, 0);
  assert.equal(plNone.segments.length, 0);
});

test('SequencePlayer injects @media (max-width: 600px) mobile reflow rules for controls, scrubber, and 44px touch targets', () => {
  const pl = buildSequencePlaylist(
    {version: 1, boxes: [{id: 'a', frames: 48, exact: true}]},
    {ok: true, boxes: [makeStatusBox('a', 'a.mp4', {frames: 48})]},
    viewUrl,
  );
  const player = new SequencePlayer(pl);
  const css = document.getElementById('h3csp-style')?.textContent ?? '';
  const mobileBlockMatch = /@media\s*\(\s*max-width:\s*600px\s*\)\s*\{([\s\S]*?)\n\}/.exec(css);
  assert.ok(mobileBlockMatch, 'h3csp-style must include a @media (max-width: 600px) block');
  const mobileCss = mobileBlockMatch[1];

  assert.match(
    mobileCss,
    /\.h3csp-root\s+\.h3csp-controls\s*\{[^}]*flex-wrap:\s*wrap[^}]*gap:\s*4px[^}]*padding:\s*6px\s+8px/i,
    'mobile controls must wrap with compact gap and padding',
  );
  assert.match(
    mobileCss,
    /\.h3csp-root\s+\.h3csp-scrubber-wrap\s*\{[^}]*flex:\s*1\s+1\s+100%[^}]*order:\s*-1[^}]*height:\s*auto[^}]*min-height:\s*36px/i,
    'mobile scrubber-wrap must span full first row with auto height and min-height 36px',
  );
  assert.match(
    mobileCss,
    /\.h3csp-root\s+(?:\.h3csp-scrubber-wrap\s+)?\.h3csp-scrubber\s*\{[^}]*min-height:\s*36px/i,
    'mobile scrubber must override Studio input min-height cleanly without overflowing wrap',
  );
  assert.match(
    mobileCss,
    /\.h3csp-root\s+\.h3csp-btn\s*\{[^}]*min-width:\s*44px[^}]*min-height:\s*44px[^}]*padding:\s*6px/i,
    'mobile player buttons must keep 44x44 touch targets with compact padding',
  );
  player.destroy();
});

test('SequencePlayer updatePlaylist clamps active _region when duration shrinks and clears/pauses emptied region without looping', () => {
  useFakeClock(11000);
  try {
    // 1. Shrinking-clamp: 2 clips (4s total), looping region [1.0, 3.8] -> clip B trimmed to 1s (3s total).
    const twoFullState = {
      version: 1,
      boxes: [
        {id: 'a', frames: 48, exact: true}, // 0..2s
        {id: 'b', frames: 48, exact: true}, // 2..4s
      ],
    };
    const twoFullStatus = {
      ok: true,
      boxes: [makeStatusBox('a', 'a.mp4', {frames: 48}), makeStatusBox('b', 'b.mp4', {frames: 48})],
    };
    const pl4s = buildSequencePlaylist(twoFullState, twoFullStatus, viewUrl);
    const player = new SequencePlayer(pl4s);
    const [v0, v1] = player.root.querySelectorAll('video');
    v0.readyState = 4;
    v0.fire('loadeddata');

    player.playRegion({start: 1.0, end: 3.8, loop: true});
    assert.equal(player.paused, false);
    assert.deepEqual(player._region, {start: 1.0, end: 3.8, loop: true});

    // Shrink clip B to 24 frames (1s) -> total duration becomes 3s; region must clamp end to 3.0.
    const pl3s = buildSequencePlaylist(
      {
        version: 1,
        boxes: [
          {id: 'a', frames: 48, exact: true},
          {id: 'b', frames: 48, exact: true, trim_in: 0, trim_out: 24},
        ],
      },
      twoFullStatus,
      viewUrl,
    );
    assert.equal(pl3s.totalDuration, 3);
    player.updatePlaylist(pl3s);
    assert.equal(player.paused, false, 'non-empty clamped region keeps playing');
    assert.deepEqual(player._region, {start: 1.0, end: 3.0, loop: true});

    // Advance into clip B and reach clamped end (3.0s = 1.0s into clip B) -> loops back to 1.0s.
    player._seekInternal(2.5, {fromRegion: true, emit: false});
    const activeInB = player.root.querySelectorAll('video').find((v) => v.classList.contains('h3csp-active'));
    activeInB.currentTime = 0.99;
    stepRaf(16);
    assert.equal(player.paused, false);
    assert.ok(Math.abs(player.currentTime - 1.0) < 0.02, `expected loop to 1.0, got ${player.currentTime}`);

    // 2. Emptied-region clear: looping region [2.2, 2.9] inside clip B, then clip B deleted -> duration shrinks to 2s <= region.start.
    player.playRegion({start: 2.2, end: 2.9, loop: true});
    assert.equal(player.paused, false);
    assert.deepEqual(player._region, {start: 2.2, end: 2.9, loop: true});

    const pl2s = buildSequencePlaylist(
      {version: 1, boxes: [{id: 'a', frames: 48, exact: true}]},
      {ok: true, boxes: [makeStatusBox('a', 'a.mp4', {frames: 48})]},
      viewUrl,
    );
    assert.equal(pl2s.totalDuration, 2);

    const timeUpdates = [];
    player.onTimeUpdate = (t) => timeUpdates.push(t);
    player.updatePlaylist(pl2s);

    assert.equal(player._region, null, 'emptied region must be cleared');
    assert.equal(player.paused, true, 'playing past an emptied region must pause instead of seek-looping');
    assert.equal(player.currentTime, 2, 'currentTime clamps to new duration');
    assert.equal(rafQueue.size, 0, 'no rAF tick loop may remain scheduled after pausing emptied region');

    // Stepping rAF repeatedly must not trigger any further seeks or updates.
    const updatesAfterClear = timeUpdates.length;
    for (let i = 0; i < 5; i++) stepRaf(16);
    assert.equal(timeUpdates.length, updatesAfterClear, 'no infinite 60fps seek loop after emptied region');
    assert.equal(player.paused, true);

    player.destroy();
  } finally {
    restoreClock();
  }
});

test('SequencePlayer keeps continuous soundtrack playing without force-seeking across segment transitions', () => {
  useFakeClock(12000);
  try {
    const state = {
      version: 1,
      boxes: [
        {id: 'a', frames: 48, exact: true}, // 0..2s
        {id: 'b', frames: 48, exact: true}, // 2..4s
        {id: 'c', frames: 48, exact: true}, // 4..6s
      ],
      audio_clips: [
        {slot: 'audio5', start: 0, source_start: 0, duration: 6, in_full_video: true},
      ],
    };
    const status = {
      ok: true,
      boxes: [makeStatusBox('a', 'a.mp4'), makeStatusBox('b', 'b.mp4'), makeStatusBox('c', 'c.mp4')],
      soundtrack_files: {audio5: {filename: 'master.wav', subfolder: '', type: 'input'}},
    };
    const pl = buildSequencePlaylist(state, status, viewUrl);
    const player = new SequencePlayer(pl);
    const [v0, v1] = player.root.querySelectorAll('video');
    const [audioEl] = player.root.querySelectorAll('audio');
    v0.readyState = 4;
    v1.readyState = 4;
    audioEl.readyState = 4;
    audioEl.seeking = false;

    let audioTime = 0;
    let audioSeeks = 0;
    Object.defineProperty(audioEl, 'currentTime', {
      configurable: true,
      get() { return audioTime; },
      set(val) {
        audioSeeks += 1;
        audioTime = val;
      },
    });

    v0.fire('loadeddata');
    player.play();
    audioSeeks = 0;

    // Video finishes clip A slightly early (1.99s) while audio is only at 1.96s (40ms behind boundary).
    // Player must hold on clip A's last frame until master audio reaches 2.0s instead of cutting early.
    v0.currentTime = 1.99;
    audioTime = 1.96;
    stepRaf(16);
    assert.equal(player._activeIndex, 0, 'must hold segment briefly when continuous audio has not reached boundary');
    assert.equal(audioSeeks, 0, 'must not force-seek continuous audio while holding');

    // Once audio reaches the boundary (2.00s), swap to clip B with ZERO audio seeks!
    audioTime = 2.0;
    stepRaf(16);
    assert.equal(player._activeIndex, 1, 'must advance to clip B once master audio reaches boundary');
    assert.equal(audioSeeks, 0, 'must not force-seek continuous playing audio on segment advance');
    assert.equal(audioEl.paused, false);

    // Next cut where video finishes right at audio time 3.995s: no audio seek!
    v1.currentTime = 1.99;
    audioTime = 3.995;
    stepRaf(16);
    assert.equal(player._activeIndex, 2);
    assert.equal(audioSeeks, 0, 'must not force-seek continuous audio across subsequent cuts');

    // Periodic drift check must NOT cancel an in-flight seek or seek when readyState === 0.
    audioTime = 4.0;
    audioEl.seeking = true;
    v0.currentTime = 0.5;
    stepRaf(120);
    assert.equal(audioSeeks, 0, 'must not re-seek while audio.seeking is true');

    audioEl.seeking = false;
    audioEl.readyState = 0;
    stepRaf(120);
    assert.equal(audioSeeks, 0, 'must not drift-seek while audio.readyState === 0');

    // When a paused audio element enters a window on segment advance (e.g. after a gap), it starts immediately without throttle.
    const gapState = {
      version: 1,
      tracks: [{id: 'v1', type: 'video', name: 'Video 1'}],
      boxes: [
        {id: 'a', frames: 24, exact: true, track: 'v1', start: 0},  // 0..1s (no audio)
        {id: 'b', frames: 48, exact: true, track: 'v1', start: 24}, // 1..3s (audio starts at 1s, source 10s)
      ],
      audio_clips: [
        {slot: 'audio5', start: 1, source_start: 10, duration: 2, in_full_video: true},
      ],
    };
    const gapStatus = {
      ok: true,
      boxes: [makeStatusBox('a', 'a.mp4', {frames: 24}), makeStatusBox('b', 'b.mp4', {frames: 48})],
      soundtrack_files: {audio5: {filename: 'master.wav', subfolder: '', type: 'input'}},
    };
    const gapPlayer = new SequencePlayer(buildSequencePlaylist(gapState, gapStatus, viewUrl));
    const [gv0, gv1] = gapPlayer.root.querySelectorAll('video');
    const [gAudio] = gapPlayer.root.querySelectorAll('audio');
    gv0.readyState = 4;
    gv1.readyState = 4;
    gAudio.readyState = 4;
    gAudio.seeking = false;
    gapPlayer.play();
    assert.equal(gAudio.paused, true);
    gv0.currentTime = 0.99;
    stepRaf(16); // < 100ms throttle, crosses into window [1..3s]
    assert.equal(gAudio.paused, false, 'audio must start immediately when crossing into a window on advance');
    assert.ok(Math.abs(gAudio.currentTime - 10) < 1e-6, `expected audio seek to 10s, got ${gAudio.currentTime}`);

    gapPlayer.destroy();
    player.destroy();
  } finally {
    restoreClock();
  }
});

test('SequencePlayer keeps .h3csp-standby decoder-warm without visibility: hidden', () => {
  const pl = buildSequencePlaylist(
    {version: 1, boxes: [{id: 'a', frames: 48, exact: true}]},
    {ok: true, boxes: [makeStatusBox('a', 'a.mp4', {frames: 48})]},
    viewUrl,
  );
  const player = new SequencePlayer(pl);
  const css = document.getElementById('h3csp-style')?.textContent ?? '';
  const standbyMatch = /\.h3csp-standby\s*\{([^}]*)\}/.exec(css);
  assert.ok(standbyMatch, '.h3csp-standby rule must exist');
  assert.match(standbyMatch[1], /opacity:\s*0/);
  assert.match(standbyMatch[1], /pointer-events:\s*none/);
  assert.doesNotMatch(standbyMatch[1], /visibility:\s*hidden/);
  player.destroy();
});

test('buildSequencePlaylist skips stale or non-done bridges and _syncVideoToMasterAudio restores playbackRate on audio drop', () => {
  const state = {
    version: 1,
    boxes: [
      {id: 'a', frames: 48, exact: true},
      {id: 'b', frames: 48, exact: true, cut: true},
    ],
    bridges: [
      {before: 'b', mode: 'flf2va', frames: 24},
    ],
  };

  // Bridge with video file on disk but edge_stale: true must NOT splice into SequencePlayer.
  const stalePl = buildSequencePlaylist(state, {
    ok: true,
    boxes: [makeStatusBox('a', 'a.mp4'), makeStatusBox('b', 'b.mp4')],
    bridges: [{box: 'b', mode: 'flf2va', status: 'done', edge_stale: true, video: {file: {filename: 'old_br.mp4'}, frames: 24}}],
  }, viewUrl);
  assert.equal(stalePl.hasPendingBridge, true);
  assert.deepEqual(stalePl.segments.map((s) => s.id), ['box:a', 'box:b']);

  // Bridge with status !== 'done' (e.g. 'outdated' or 'next') with older video file must NOT splice.
  const outdatedPl = buildSequencePlaylist(state, {
    ok: true,
    boxes: [makeStatusBox('a', 'a.mp4'), makeStatusBox('b', 'b.mp4')],
    bridges: [{box: 'b', mode: 'flf2va', status: 'next', video: {file: {filename: 'old_br.mp4'}, frames: 24}}],
  }, viewUrl);
  assert.equal(outdatedPl.hasPendingBridge, true);
  assert.deepEqual(outdatedPl.segments.map((s) => s.id), ['box:a', 'box:b']);

  // _syncVideoToMasterAudio restores active.playbackRate when masterAudioTime becomes null.
  const player = new SequencePlayer(buildSequencePlaylist(
    {version: 1, boxes: [{id: 'a', frames: 48, exact: true}]},
    {ok: true, boxes: [makeStatusBox('a', 'a.mp4', {frames: 48})]},
    viewUrl,
  ));
  try {
    player._playbackRate = 1;
    const fakeVideo = {playbackRate: 1.18, seeking: false, readyState: 4};
    player._syncVideoToMasterAudio(fakeVideo, {kind: 'box'}, null);
    assert.equal(fakeVideo.playbackRate, 1, 'playbackRate must reset to baseRate when masterAudioTime is null');
  } finally {
    player.destroy();
  }
});

test('SequencePlayer coalesces input scrub via rAF, updates readout immediately, keeps same-segment seeks immediate, and debounces cross-segment loads', () => {
  const boxes = Array.from({length: 10}, (_, i) => ({id: `c${i + 1}`, frames: 48, exact: true, cut: i > 0}));
  const statusBoxes = boxes.map((b) => makeStatusBox(b.id, `${b.id}.mp4`, {frames: 48}));
  const pl = buildSequencePlaylist({version: 1, boxes}, {ok: true, boxes: statusBoxes}, viewUrl);

  const rafQueue = [];
  const timers = new Map();
  let nextTimerId = 1;
  const origRaf = globalThis.requestAnimationFrame;
  const origCancelRaf = globalThis.cancelAnimationFrame;
  const origSetTimeout = globalThis.setTimeout;
  const origClearTimeout = globalThis.clearTimeout;
  globalThis.requestAnimationFrame = (cb) => { rafQueue.push(cb); return rafQueue.length; };
  globalThis.cancelAnimationFrame = () => {};
  globalThis.setTimeout = (cb, ms) => { const id = nextTimerId++; timers.set(id, {cb, ms}); return id; };
  globalThis.clearTimeout = (id) => { timers.delete(id); };

  const player = new SequencePlayer(pl);
  try {
    // Track src loads on active/standby video slots after initial load.
    let srcLoads = 0;
    for (const v of player._slots) {
      const origLoad = v.load.bind(v);
      v.load = () => { srcLoads += 1; return origLoad(); };
    }

    // 1. Same-segment rapid input events coalesce to 1 rAF and seek currentTime immediately without src reload.
    player._scrubber.value = '0.5';
    player._scrubber.fire('input');
    player._scrubber.value = '1.25';
    player._scrubber.fire('input');
    assert.equal(rafQueue.length, 1, 'multiple input events before rAF must coalesce into 1 scheduled rAF');
    assert.match(player._timeEl.textContent, /0:01 \/ 0:20/, 'time readout must update immediately before rAF fires');
    rafQueue.shift()();
    const activeVideo = player._slots[player._activeSlotIdx];
    assert.ok(Math.abs(activeVideo.currentTime - 1.25) < 0.05, 'same-segment scrub must seek currentTime immediately');
    assert.equal(srcLoads, 0, 'same-segment scrub must not reload media src');

    // 2. Rapid cross-segment scrub across 10 segments updates readout immediately but debounces media src load.
    for (let seg = 1; seg < 10; seg += 1) {
      player._scrubber.value = String(seg * 2 + 0.5);
      player._scrubber.fire('input');
      if (rafQueue.length) rafQueue.shift()();
    }
    assert.equal(srcLoads, 0, 'rapid cross-segment scrub must not call load() before settle or change');
    assert.match(player._clipEl.textContent, /Clip 10/, 'clip readout must reflect target segment immediately');
    assert.equal(timers.size, 1, 'a single settle timer must be pending');

    // 3. Firing change (pointer release) cancels the settle timer and commits the final segment immediately.
    player._scrubber.value = String(9 * 2 + 0.5);
    player._scrubber.fire('change');
    assert.equal(timers.size, 0, 'change must cancel pending settle timer');
    assert.equal(srcLoads, 1, 'change must load only the final target segment once');
    assert.equal(player._activeIndex, 9);
  } finally {
    player.destroy();
    globalThis.requestAnimationFrame = origRaf;
    globalThis.cancelAnimationFrame = origCancelRaf;
    globalThis.setTimeout = origSetTimeout;
    globalThis.clearTimeout = origClearTimeout;
  }
});

test('hasPlayableSequence matches buildSequencePlaylist().segments.length > 0 across edge cases and multi-track timelines', () => {
  const assertParity = (label, state, status, expected) => {
    const actual = hasPlayableSequence(state, status);
    const pl = buildSequencePlaylist(state, status?.ok === false ? null : status, viewUrl);
    assert.equal(actual, expected, `${label}: expected hasPlayableSequence=${expected}`);
    assert.equal(actual, pl.segments.length > 0, `${label}: must match buildSequencePlaylist().segments.length > 0`);
  };

  // Empty / invalid inputs and status.ok === false
  assertParity('null state/status', null, null, false);
  assertParity('empty boxes', {version: 1, boxes: []}, {ok: true, boxes: []}, false);
  assertParity('empty status.boxes', {version: 1, boxes: [{id: 'a', frames: 48, exact: true}]}, {ok: true, boxes: []}, false);
  assertParity(
    'status.ok === false',
    {version: 1, boxes: [{id: 'a', frames: 48, exact: true}]},
    {ok: false, boxes: [makeStatusBox('a', 'a.mp4')]},
    false,
  );

  // Partial (so_far) timeline: clip 1 rendered, clip 2 pending -> playable
  assertParity(
    'partial so_far',
    {version: 1, boxes: [{id: 'a', frames: 48, exact: true}, {id: 'b', frames: 48, exact: true}]},
    {ok: true, boxes: [makeStatusBox('a', 'a.mp4'), {id: 'b', status: 'pending'}]},
    true,
  );

  // First clip pending, second clip rendered -> not playable
  assertParity(
    'first clip pending',
    {version: 1, boxes: [{id: 'a', frames: 48, exact: true}, {id: 'b', frames: 48, exact: true}]},
    {ok: true, boxes: [{id: 'a', status: 'pending'}, makeStatusBox('b', 'b.mp4')]},
    false,
  );

  // First clip trimmed to 0 visible frames, second clip rendered -> playable
  assertParity(
    'first clip visibleFrames === 0, second rendered',
    {version: 1, boxes: [{id: 'a', frames: 48, exact: true, trim_in: 48, trim_out: 48}, {id: 'b', frames: 48, exact: true}]},
    {ok: true, boxes: [{id: 'a', status: 'pending'}, makeStatusBox('b', 'b.mp4')]},
    true,
  );

  // First clip trimmed to 0 visible frames, second pending -> not playable
  assertParity(
    'first clip visibleFrames === 0, second pending',
    {version: 1, boxes: [{id: 'a', frames: 48, exact: true, trim_in: 48, trim_out: 48}, {id: 'b', frames: 48, exact: true}]},
    {ok: true, boxes: [makeStatusBox('a', 'a.mp4'), {id: 'b', status: 'pending'}]},
    false,
  );

  // First clip has status === 'missing' even with video file -> not playable
  assertParity(
    'first clip status missing',
    {version: 1, boxes: [{id: 'a', frames: 48, exact: true}]},
    {ok: true, boxes: [makeStatusBox('a', 'a.mp4', {status: 'missing'})]},
    false,
  );

  // First clip has stack.file instead of video.file -> playable
  assertParity(
    'first clip stack.file only',
    {version: 1, boxes: [{id: 'a', frames: 48, exact: true}]},
    {ok: true, boxes: [{id: 'a', status: 'done', stack: {file: {filename: 'a_stack.mp4'}, frames: 48, fps: 24}}]},
    true,
  );

  // Reordered status.boxes and positional (unkeyed) status.boxes
  assertParity(
    'reordered status.boxes',
    {version: 1, boxes: [{id: 'a', frames: 48, exact: true}, {id: 'b', frames: 48, exact: true}]},
    {ok: true, boxes: [makeStatusBox('b', 'b.mp4'), makeStatusBox('a', 'a.mp4')]},
    true,
  );
  assertParity(
    'positional unkeyed status.boxes',
    {version: 1, boxes: [{id: 'a', frames: 48, exact: true}]},
    {ok: true, boxes: [{status: 'done', video: {file: {filename: 'a.mp4'}}}]},
    true,
  );

  // Multi-track: no files at all -> false
  const multiTracks = [{id: 'v1', type: 'video'}, {id: 'v2', type: 'video'}];
  assertParity(
    'multi-track no files',
    {version: 1, tracks: multiTracks, boxes: [{id: 'a', frames: 48, exact: true, track: 'v1', start: 48}]},
    {ok: true, boxes: [{id: 'a', status: 'pending'}]},
    false,
  );

  // Multi-track: leading gap [0..48), then rendered clip [48..96) -> true
  assertParity(
    'multi-track leading gap then rendered',
    {
      version: 1,
      tracks: multiTracks,
      boxes: [
        {id: 'a', frames: 48, exact: true, track: 'v1', start: 48},
        {id: 'b', frames: 48, exact: true, track: 'v2', start: 120},
      ],
    },
    {ok: true, boxes: [makeStatusBox('a', 'a.mp4'), {id: 'b', status: 'pending'}]},
    true,
  );

  // Multi-track: leading gap [0..48), then unrendered clip [48..96) while later clip is rendered -> false
  assertParity(
    'multi-track leading gap then unrendered',
    {
      version: 1,
      tracks: multiTracks,
      boxes: [
        {id: 'a', frames: 48, exact: true, track: 'v1', start: 48},
        {id: 'b', frames: 48, exact: true, track: 'v2', start: 120},
      ],
    },
    {ok: true, boxes: [{id: 'a', status: 'pending'}, makeStatusBox('b', 'b.mp4')]},
    false,
  );

  // Multi-track: higher-priority track v2 overlaps v1 at frame 0; v2 is visible first
  assertParity(
    'multi-track overlap top clip rendered',
    {
      version: 1,
      tracks: multiTracks,
      boxes: [
        {id: 'a', frames: 48, exact: true, track: 'v1', start: 0},
        {id: 'b', frames: 48, exact: true, track: 'v2', start: 0},
      ],
    },
    {ok: true, boxes: [{id: 'a', status: 'pending'}, makeStatusBox('b', 'b.mp4')]},
    true,
  );
  assertParity(
    'multi-track overlap top clip missing',
    {
      version: 1,
      tracks: multiTracks,
      boxes: [
        {id: 'a', frames: 48, exact: true, track: 'v1', start: 0},
        {id: 'b', frames: 48, exact: true, track: 'v2', start: 0},
      ],
    },
    {ok: true, boxes: [makeStatusBox('a', 'a.mp4'), {id: 'b', status: 'pending'}]},
    false,
  );
});

test('SequencePlayer.seek(sec, {scrubbing}) coalesces via rAF, defers cross-segment loads for 120ms, and commits immediately on scrubbing: false', () => {
  const boxes = Array.from({length: 6}, (_, i) => ({id: `c${i + 1}`, frames: 48, exact: true, cut: i > 0}));
  const statusBoxes = boxes.map((b) => makeStatusBox(b.id, `${b.id}.mp4`, {frames: 48}));
  const pl = buildSequencePlaylist({version: 1, boxes}, {ok: true, boxes: statusBoxes}, viewUrl);

  const rafQueue = [];
  const timers = new Map();
  let nextTimerId = 1;
  const origRaf = globalThis.requestAnimationFrame;
  const origCancelRaf = globalThis.cancelAnimationFrame;
  const origSetTimeout = globalThis.setTimeout;
  const origClearTimeout = globalThis.clearTimeout;
  globalThis.requestAnimationFrame = (cb) => { rafQueue.push(cb); return rafQueue.length; };
  globalThis.cancelAnimationFrame = () => {};
  globalThis.setTimeout = (cb, ms) => { const id = nextTimerId++; timers.set(id, {cb, ms}); return id; };
  globalThis.clearTimeout = (id) => { timers.delete(id); };

  const player = new SequencePlayer(pl);
  try {
    let segmentLoads = 0;
    const origLoadSeg = player._loadSegmentIntoActive.bind(player);
    player._loadSegmentIntoActive = (...args) => {
      segmentLoads += 1;
      return origLoadSeg(...args);
    };
    let audioSyncs = 0;
    const origSyncAudio = player._syncAudio.bind(player);
    player._syncAudio = (force) => {
      if (force) audioSyncs += 1;
      return origSyncAudio(force);
    };

    // 1. Same-segment scrubbing coalesces multiple seeks into 1 rAF and updates readout immediately.
    player.seek(0.4, {scrubbing: true});
    player.seek(1.1, {scrubbing: true});
    assert.equal(rafQueue.length, 1, 'multiple seek({scrubbing: true}) calls coalesce to 1 rAF');
    assert.ok(Math.abs(player.currentTime - 1.1) < 1e-6, 'currentTime/readout updates immediately before rAF');
    assert.match(player._timeEl.textContent, /0:01 \/ 0:12/);
    rafQueue.shift()();
    assert.ok(Math.abs(player._slots[player._activeSlotIdx].currentTime - 1.1) < 0.05);
    assert.equal(segmentLoads, 0, 'same-segment scrub does not reload video src');

    // 2. Rapid cross-segment scrubbing defers _loadSegmentIntoActive() and _syncAudio(true) for 120ms.
    audioSyncs = 0;
    for (let seg = 1; seg < 6; seg += 1) {
      player.seek(seg * 2 + 0.5, {scrubbing: true});
      if (rafQueue.length) rafQueue.shift()();
    }
    assert.equal(segmentLoads, 0, 'cross-segment seek({scrubbing: true}) must defer _loadSegmentIntoActive()');
    assert.equal(audioSyncs, 0, 'cross-segment seek({scrubbing: true}) must defer _syncAudio(true)');
    assert.match(player._clipEl.textContent, /Clip 6/, 'clip readout updates immediately');
    assert.equal(timers.size, 1, 'single 120ms settle timer pending');
    const [pendingTimer] = [...timers.values()];
    assert.equal(pendingTimer.ms, 120);

    // 3. Releasing (seek with scrubbing: false) cancels settle timer and loads only final segment once.
    player.seek(10.5, {scrubbing: false});
    assert.equal(timers.size, 0, 'seek({scrubbing: false}) cancels pending settle timer');
    assert.equal(segmentLoads, 1, 'seek({scrubbing: false}) loads only the final target segment once');
    assert.equal(audioSyncs, 1, 'seek({scrubbing: false}) syncs audio once on commit');
    assert.equal(player._activeIndex, 5);
    assert.match(player._activeSlot().getAttribute('src'), /c6\.mp4/);

    // 4. Pausing during scrub lets 120ms settle timer commit deferred segment automatically.
    segmentLoads = 0;
    player.seek(4.5, {scrubbing: true});
    if (rafQueue.length) rafQueue.shift()();
    assert.equal(segmentLoads, 0);
    assert.equal(timers.size, 1);
    const [settleEntry] = [...timers.values()];
    timers.clear();
    settleEntry.cb();
    assert.equal(segmentLoads, 1, '120ms settle timer commits deferred cross-segment load');
    assert.equal(player._activeIndex, 2);
    assert.match(player._activeSlot().getAttribute('src'), /c3\.mp4/);

    // 5. Direct seek(sec) without options commits immediately (backward compatibility).
    segmentLoads = 0;
    player.seek(0.5);
    assert.equal(segmentLoads, 1, 'direct seek(sec) without options commits immediately');
    assert.equal(player._activeIndex, 0);
    assert.match(player._activeSlot().getAttribute('src'), /c1\.mp4/);
  } finally {
    player.destroy();
    globalThis.requestAnimationFrame = origRaf;
    globalThis.cancelAnimationFrame = origCancelRaf;
    globalThis.setTimeout = origSetTimeout;
    globalThis.clearTimeout = origClearTimeout;
  }
});

test('SequencePlayer toggle buttons keep stable labels, swap soundOff icon, sync fullscreenchange, and expose accessible scrubber', () => {
  const docListeners = new Map();
  const origDocAdd = document.addEventListener;
  const origDocRemove = document.removeEventListener;
  const origFullscreen = document.fullscreenElement;
  document.addEventListener = (type, fn) => {
    if (!docListeners.has(type)) docListeners.set(type, new Set());
    docListeners.get(type).add(fn);
  };
  document.removeEventListener = (type, fn) => {
    docListeners.get(type)?.delete(fn);
  };
  document.fullscreenElement = null;
  const emitFullscreenChange = () => {
    for (const fn of [...(docListeners.get('fullscreenchange') ?? [])]) fn({type: 'fullscreenchange'});
  };

  const state = {
    version: 1,
    boxes: [
      {id: 'a', frames: 96, exact: true},
      {id: 'b', frames: 96, exact: true, cut: true},
      {id: 'c', frames: 96, exact: true, cut: true},
    ],
  };
  const status = {
    ok: true,
    boxes: [
      makeStatusBox('a', 'a.mp4', {frames: 96}),
      makeStatusBox('b', 'b.mp4', {frames: 96}),
      makeStatusBox('c', 'c.mp4', {frames: 96}),
    ],
  };
  const pl = buildSequencePlaylist(state, status, viewUrl); // 12s total, 3 clips (4s each)
  const player = new SequencePlayer(pl);
  try {
    // 1. Play button: stable aria-label="Play", accurate aria-pressed, icon swap
    assert.equal(player._playBtn.getAttribute('aria-label'), 'Play');
    assert.equal(player._playBtn.getAttribute('aria-pressed'), 'false');
    assert.equal(player._playBtn.dataset.toggleIcon, 'play');

    player.play();
    assert.equal(player._playBtn.getAttribute('aria-label'), 'Play');
    assert.equal(player._playBtn.getAttribute('aria-pressed'), 'true');
    assert.equal(player._playBtn.dataset.toggleIcon, 'pause');

    player.pause();
    assert.equal(player._playBtn.getAttribute('aria-label'), 'Play');
    assert.equal(player._playBtn.getAttribute('aria-pressed'), 'false');
    assert.equal(player._playBtn.dataset.toggleIcon, 'play');

    // 2. Mute button: stable aria-label="Mute", accurate aria-pressed, soundOff slashed icon + .is-muted
    const svgPath = (btn) => btn.firstElementChild?.firstElementChild?.getAttribute('d') ?? '';
    assert.equal(player._muteBtn.getAttribute('aria-label'), 'Mute');
    assert.equal(player._muteBtn.getAttribute('aria-pressed'), 'false');
    assert.equal(player._muteBtn.classList.contains('is-muted'), false);
    assert.equal(player._muteBtn.dataset.toggleIcon, 'sound');
    const unmutedPath = svgPath(player._muteBtn);

    player._muteBtn.dispatchEvent({type: 'click', detail: 0, bubbles: true, preventDefault() {}});
    assert.equal(player.muted, true);
    assert.equal(player._muteBtn.getAttribute('aria-label'), 'Mute');
    assert.equal(player._muteBtn.getAttribute('aria-pressed'), 'true');
    assert.equal(player._muteBtn.classList.contains('is-muted'), true);
    assert.equal(player._muteBtn.dataset.toggleIcon, 'soundOff');
    const mutedPath = svgPath(player._muteBtn);
    assert.notEqual(mutedPath, unmutedPath, 'muted state must swap SVG icon path, not rely on color alone');
    assert.match(mutedPath, /M3 3l18 18/, 'soundOff icon must include diagonal slash');

    // 3. Fullscreen button: stable aria-label="Fullscreen", syncs via fullscreenchange (including Escape exit)
    assert.equal(player._fullscreenBtn.getAttribute('aria-label'), 'Fullscreen');
    assert.equal(player._fullscreenBtn.getAttribute('aria-pressed'), 'false');
    assert.equal(player._fullscreenBtn.dataset.toggleIcon, 'maximize');

    document.fullscreenElement = player.root;
    emitFullscreenChange();
    assert.equal(player._fullscreenBtn.getAttribute('aria-label'), 'Fullscreen');
    assert.equal(player._fullscreenBtn.getAttribute('aria-pressed'), 'true');
    assert.equal(player._fullscreenBtn.dataset.toggleIcon, 'minimize');

    // Simulate Escape exiting fullscreen
    document.fullscreenElement = null;
    emitFullscreenChange();
    assert.equal(player._fullscreenBtn.getAttribute('aria-label'), 'Fullscreen');
    assert.equal(player._fullscreenBtn.getAttribute('aria-pressed'), 'false');
    assert.equal(player._fullscreenBtn.dataset.toggleIcon, 'maximize');

    // 4. Scrubber: deterministic step (not 'any'), formatted aria-valuetext, and Arrow/Shift/Home/End stepping
    assert.notEqual(player._scrubber.step, 'any');
    assert.ok(Number.isFinite(Number(player._scrubber.step)) && Number(player._scrubber.step) > 0);
    assert.equal(player._scrubber.getAttribute('aria-valuetext'), '0:00 of 0:12, Clip 1/3');

    const scrubKey = (key, extra = {}) => {
      let prevented = false;
      player._scrubber.dispatchEvent({
        type: 'keydown',
        key,
        shiftKey: false,
        ctrlKey: false,
        metaKey: false,
        altKey: false,
        bubbles: true,
        preventDefault() { prevented = true; },
        stopPropagation() {},
        ...extra,
      });
      return prevented;
    };

    assert.equal(scrubKey('ArrowRight'), true);
    assert.equal(player.currentTime, 1);
    assert.equal(player._scrubber.getAttribute('aria-valuetext'), '0:01 of 0:12, Clip 1/3');

    assert.equal(scrubKey('ArrowRight', {shiftKey: true}), true);
    assert.equal(player.currentTime, 6);
    assert.equal(player._scrubber.getAttribute('aria-valuetext'), '0:06 of 0:12, Clip 2/3');

    assert.equal(scrubKey('ArrowLeft'), true);
    assert.equal(player.currentTime, 5);
    assert.equal(player._scrubber.getAttribute('aria-valuetext'), '0:05 of 0:12, Clip 2/3');

    assert.equal(scrubKey('End'), true);
    assert.equal(player.currentTime, 12);
    assert.equal(player._scrubber.getAttribute('aria-valuetext'), '0:12 of 0:12, Clip 3/3');

    assert.equal(scrubKey('Home'), true);
    assert.equal(player.currentTime, 0);
    assert.equal(player._scrubber.getAttribute('aria-valuetext'), '0:00 of 0:12, Clip 1/3');

    // Scrub readout update also updates aria-valuetext immediately
    player._updateScrubReadout(4.2);
    assert.equal(player._scrubber.getAttribute('aria-valuetext'), '0:04 of 0:12, Clip 2/3');

    // 5. destroy() removes document fullscreenchange listener
    assert.equal(docListeners.get('fullscreenchange')?.size, 1);
    player.destroy();
    assert.equal(docListeners.get('fullscreenchange')?.size, 0);
  } finally {
    player.destroy();
    document.addEventListener = origDocAdd;
    document.removeEventListener = origDocRemove;
    document.fullscreenElement = origFullscreen;
  }
});

test('Studio.currentSequencePlaylist memoizes by (editor, state, editRevision, status) and invalidates on edits or status updates', async () => {
  const {Studio} = await import('../../web/h3c_studio.mjs');
  const studio = Object.create(Studio.prototype);
  const state = {
    version: 1,
    boxes: [
      {id: 'a', frames: 48, exact: true, cut: true},
      {id: 'b', frames: 48, exact: true, cut: true},
    ],
    bridges: [],
    audio_clips: [],
  };
  const status1 = {
    ok: true,
    boxes: [
      makeStatusBox('a', 'a.mp4', {frames: 48}),
      {id: 'b', status: 'pending'},
    ],
  };
  const editor = {state, status: status1, editRevision: 1};
  studio.host = {editor, viewUrl};

  // Repeated calls with unchanged inputs return the exact same cached playlist object.
  const pl1 = studio.currentSequencePlaylist();
  const pl2 = studio.currentSequencePlaylist();
  assert.strictEqual(pl1, pl2, 'unchanged state/status/editRevision must hit memoized playlist');
  assert.equal(pl1.renderedBoxes, 1);
  assert.equal(pl1.totalDuration, 2);

  // In-place clip edit + editRevision increment invalidates immediately.
  state.boxes[0].trim_in = 24;
  editor.editRevision += 1;
  const plTrimmed = studio.currentSequencePlaylist();
  assert.notStrictEqual(plTrimmed, pl1, 'in-place clip edit with editRevision bump must invalidate cache');
  assert.equal(plTrimmed.totalDuration, 1);
  assert.strictEqual(studio.currentSequencePlaylist(), plTrimmed, 'subsequent call hits updated cache');

  // In-place audio edit + editRevision increment invalidates immediately.
  state.audio_clips.push({
    slot: 'audio1',
    file: {filename: 'score.wav'},
    start: 0,
    source_start: 0,
    duration: 2,
    source_duration: 2,
    in_full_video: true,
  });
  editor.editRevision += 1;
  const plAudio = studio.currentSequencePlaylist();
  assert.notStrictEqual(plAudio, plTrimmed, 'audio edit with editRevision bump must invalidate cache');
  assert.equal(plAudio.audioTracks.length, 1);

  // In-place bridge edit + editRevision increment invalidates immediately.
  state.bridges.push({before: 'b', frames: 12});
  editor.editRevision += 1;
  const plBridge = studio.currentSequencePlaylist();
  assert.notStrictEqual(plBridge, plAudio, 'bridge edit with editRevision bump must invalidate cache');

  // Render status update invalidates immediately.
  editor.status = {
    ok: true,
    boxes: [
      makeStatusBox('a', 'a.mp4', {frames: 48}),
      makeStatusBox('b', 'b.mp4', {frames: 48}),
    ],
  };
  const plStatus = studio.currentSequencePlaylist();
  assert.notStrictEqual(plStatus, plBridge, 'new status object must invalidate cache');
  assert.equal(plStatus.renderedBoxes, 2);
  assert.equal(plStatus.mode, 'full');

  // Replacing editor.state invalidates even if editRevision stays the same.
  editor.state = {
    version: 1,
    boxes: [{id: 'a', frames: 48, exact: true, cut: true}],
  };
  const plReplaced = studio.currentSequencePlaylist();
  assert.notStrictEqual(plReplaced, plStatus, 'replacing editor.state reference must invalidate cache');
  assert.equal(plReplaced.totalBoxes, 1);

  // Explicit invalidation hook clears cache.
  studio.invalidateSequencePlaylist();
  const plExplicit = studio.currentSequencePlaylist();
  assert.notStrictEqual(plExplicit, plReplaced, 'invalidateSequencePlaylist() must clear cache');

  // Host identity is part of the cache key even when two hosts share a prototype viewUrl method.
  class SharedHost {
    constructor(prefix, ed) { this.prefix = prefix; this.editor = ed; }
    viewUrl(file) { return `${this.prefix}/${file.filename}`; }
  }
  const hostA = new SharedHost('/host-a', editor);
  const hostB = new SharedHost('/host-b', editor);
  studio.host = hostA;
  const plHostA = studio.currentSequencePlaylist();
  assert.equal(plHostA.segments[0].url, '/host-a/a.mp4');
  assert.strictEqual(studio.currentSequencePlaylist(), plHostA, 'same host hits cache');
  studio.host = hostB;
  const plHostB = studio.currentSequencePlaylist();
  assert.notStrictEqual(plHostB, plHostA, 'different host sharing prototype viewUrl must invalidate cache');
  assert.equal(plHostB.segments[0].url, '/host-b/a.mp4');

  // Stub/custom editor without numeric editRevision bypasses memoization so in-place mutations are never stale.
  const stubState = {
    version: 1,
    boxes: [{id: 'a', frames: 48, exact: true, cut: true}],
  };
  const stubEditor = {state: stubState, status: {ok: true, boxes: [makeStatusBox('a', 'a.mp4', {frames: 48})]}};
  studio.host = {editor: stubEditor, viewUrl};
  const plStub1 = studio.currentSequencePlaylist();
  assert.equal(plStub1.totalDuration, 2);
  assert.equal(studio._sequencePlaylistCache, null, 'non-numeric editRevision must not populate cache');
  stubState.boxes[0].trim_in = 24;
  const plStub2 = studio.currentSequencePlaylist();
  assert.notStrictEqual(plStub2, plStub1, 'in-place edit on editor without numeric editRevision must rebuild');
  assert.equal(plStub2.totalDuration, 1);
});

test('Studio restore, togglePlayback, syncRangeLoopPlayback, and refreshPlayer route boolean playability to hasSequencePlayable', async () => {
  const {Studio} = await import('../../web/h3c_studio.mjs');
  const {idleWatch} = await import('../../web/h3c_render_watch.mjs');

  const makeStudioForPlayability = ({fullHref = null, status = null} = {}) => {
    const studio = Object.create(Studio.prototype);
    for (const name of [
      'screen', 'badge', 'hint', 'fullButton', 'exportMasterButton', 'continuousExportButton',
      'takeButton', 'switchButton', 'fullLinks', 'takeLinks', 'takeOpen', 'takeDownload',
      'pinButton', 'pinMenu', 'pinNote', 'soundtrackNote', 'exportStatus', 'exportProgress', 'exportMessage',
    ]) {
      studio[name] = document.createElement('div');
    }
    studio.mobileMedia = {matches: false};
    studio.root = {hidden: false};
    studio.view = 'take';
    studio.sequencePlayer = null;
    studio.pendingFullPlay = false;
    studio.pendingRegion = null;
    studio._activeRangeLoopKey = null;
    const state = {
      version: 1,
      boxes: [
        {id: 'a', frames: 48, exact: true, cut: true},
        {id: 'b', frames: 48, exact: true, cut: true},
      ],
    };
    const defaultStatus = status ?? {
      ok: true,
      full_video: fullHref ? {file: {filename: 'full.mp4'}} : null,
      boxes: [
        makeStatusBox('a', 'a.mp4', {frames: 48}),
        makeStatusBox('b', 'b.mp4', {frames: 48}),
      ],
      video_export: fullHref
        ? {mode: 'full', can_build: true, boxes: 2, total: 2, ready: true, quality: 'master', master_ready: true, needs_master: false, building: false}
        : {mode: 'full', can_build: true, boxes: 2, total: 2, ready: false, quality: null, master_ready: false, needs_master: true, building: false},
    };
    const editor = {
      selected: 0,
      editRevision: 1,
      state,
      status: defaultStatus,
      loopRange: false,
      activeRange: () => null,
      classifyActiveRange: () => ({kind: 'clip', boxIndex: 0}),
      select() {},
      setTab() {},
      box() { return this.state.boxes[this.selected]; },
      statusOf(box) { return this.status?.boxes?.find((b) => b.id === box?.id) ?? null; },
      fullLink: Object.assign(document.createElement('a'), {hidden: !fullHref}),
      partialVideo: null,
      previewVideo: null,
      cast: {pinTargets: () => []},
      host: {projectAttached: false},
    };
    if (fullHref) editor.fullLink.setAttribute('href', fullHref);
    studio.host = {
      editor,
      runningBox: () => null,
      viewUrl,
    };
    studio.syncTransport = () => {};
    studio.syncVideoLoop = () => {};
    studio.syncStarterCta = () => {};
    studio.backToViewer = () => {};
    studio.setLibrary = () => {};
    studio.setReferencesVisible = () => {};
    studio.setInspectorVisible = () => {};
    studio.setMobilePage = () => {};
    studio.refresh = () => {};
    return {studio, editor};
  };

  // 1. restore(), togglePlayback() (expanded & unmounted), syncRangeLoopPlayback() must use hasSequencePlayable()
  const {studio, editor} = makeStudioForPlayability({fullHref: null});
  let playlistCalls = 0;
  let playableCalls = 0;
  const origPlaylist = studio.currentSequencePlaylist.bind(studio);
  const origPlayable = studio.hasSequencePlayable.bind(studio);
  studio.currentSequencePlaylist = () => { playlistCalls += 1; return origPlaylist(); };
  studio.hasSequencePlayable = () => { playableCalls += 1; return origPlayable(); };

  // restoreSnapshot()
  studio.restoreSnapshot({view: 'full', selectedBoxId: 'a', resumeAt: 1.5, inspectorVisible: true}, {refreshCast: false});
  assert.equal(playlistCalls, 0, 'restoreSnapshot() must not call currentSequencePlaylist()');
  assert.equal(playableCalls, 1, 'restoreSnapshot() must call hasSequencePlayable()');
  assert.deepEqual(studio.resumeAt, {time: 1.5, playing: false});

  // togglePlayback() while expanded timeline is open (L6881)
  playableCalls = 0;
  playlistCalls = 0;
  let expandedClosed = false;
  studio.isTimelineExpanded = () => true;
  studio.setTimelineExpanded = () => { expandedClosed = true; };
  studio.activePlayer = () => ({kind: 'video', video: Object.assign(document.createElement('video'), {paused: false})});
  editor.expandedTimeline = {toggleSelectedPlayback: () => false, togglePlaybackAtPlayhead: () => false};
  studio.togglePlayback();
  assert.equal(playlistCalls, 0, 'togglePlayback() expanded path must not call currentSequencePlaylist()');
  assert.equal(playableCalls, 1, 'togglePlayback() expanded path must call hasSequencePlayable()');
  assert.equal(expandedClosed, true);

  // togglePlayback() with no active player (L6893)
  playableCalls = 0;
  playlistCalls = 0;
  let seeked = false;
  studio.isTimelineExpanded = () => false;
  studio.activePlayer = () => null;
  studio.currentPlayheadFrame = () => 0;
  studio.seekTimeline = () => { seeked = true; };
  studio.togglePlayback();
  assert.equal(playlistCalls, 0, 'togglePlayback() unmounted path must not call currentSequencePlaylist()');
  assert.equal(playableCalls, 1, 'togglePlayback() unmounted path must call hasSequencePlayable()');
  assert.equal(seeked, true);

  // syncRangeLoopPlayback() (L7100)
  playableCalls = 0;
  playlistCalls = 0;
  studio._activeRangeLoopKey = '0:48:full';
  studio._clearRegionPlayback = () => {};
  studio.playActiveRangeLoop = () => {};
  editor.loopRange = true;
  editor.activeRange = () => ({inFrame: 0, outFrame: 48});
  studio.syncRangeLoopPlayback();
  assert.equal(playlistCalls, 0, 'syncRangeLoopPlayback() must not call currentSequencePlaylist()');
  assert.equal(playableCalls, 1, 'syncRangeLoopPlayback() must call hasSequencePlayable()');

  // 2. refreshPlayer() with current full MP4 in both take and full views skips currentSequencePlaylist()
  //    and keeps fullButton text consistent even while rebuilding a ready MP4.
  const rebuildingMp4Status = {
    ok: true,
    full_video: {file: {filename: 'full.mp4'}},
    boxes: [
      makeStatusBox('a', 'a.mp4', {frames: 48}),
      makeStatusBox('b', 'b.mp4', {frames: 48}),
    ],
    video_export: {
      mode: 'full', can_build: true, boxes: 2, total: 2, ready: true,
      quality: 'draft', master_ready: false, needs_master: true, building: true, building_quality: 'master',
    },
  };
  const mp4Case = makeStudioForPlayability({fullHref: '/view/full.mp4', status: rebuildingMp4Status});
  let mp4PlaylistCalls = 0;
  let mp4PlayableCalls = 0;
  const origMp4Playlist = mp4Case.studio.currentSequencePlaylist.bind(mp4Case.studio);
  const origMp4Playable = mp4Case.studio.hasSequencePlayable.bind(mp4Case.studio);
  mp4Case.studio.currentSequencePlaylist = () => { mp4PlaylistCalls += 1; return origMp4Playlist(); };
  mp4Case.studio.hasSequencePlayable = () => { mp4PlayableCalls += 1; return origMp4Playable(); };
  mp4Case.studio.view = 'take';
  mp4Case.studio.refreshPlayer(idleWatch());
  assert.equal(mp4PlaylistCalls, 0, 'refreshPlayer() in take view with current full MP4 must skip currentSequencePlaylist()');
  assert.equal(mp4PlayableCalls, 1, 'refreshPlayer() should check hasSequencePlayable()');
  const takeViewFullLabel = mp4Case.studio.fullButton.textContent;
  assert.equal(mp4Case.studio.fullButton.title, 'Play the whole Timeline');
  assert.equal(mp4Case.studio.continuousExportButton.hidden, false);

  mp4Case.studio.view = 'full';
  mp4Case.studio.refreshPlayer(idleWatch());
  assert.equal(mp4PlaylistCalls, 0, 'refreshPlayer() in full view with current full MP4 must also skip currentSequencePlaylist()');
  assert.equal(mp4Case.studio.fullButton.textContent, takeViewFullLabel, 'fullButton label must not flip between take and full views');

  // 2b. openFullView() and playActiveRangeLoop() check hasSequencePlayable() first without building playlist unnecessarily
  playableCalls = 0;
  playlistCalls = 0;
  let setViewArg = null;
  studio.setView = (v) => { setViewArg = v; };
  studio.openFullView();
  assert.equal(playlistCalls, 0, 'openFullView() must not call currentSequencePlaylist()');
  assert.equal(playableCalls, 1, 'openFullView() must call hasSequencePlayable()');
  assert.equal(setViewArg, 'full');

  playableCalls = 0;
  playlistCalls = 0;
  delete studio.playActiveRangeLoop;
  studio.view = 'take';
  studio.activePlayer = () => null;
  studio.playRegion = () => {};
  studio.playActiveRangeLoop();
  assert.equal(playlistCalls, 0, 'playActiveRangeLoop() in preferTake path must not call currentSequencePlaylist()');
  assert.equal(playableCalls, 1, 'playActiveRangeLoop() must call hasSequencePlayable()');

  // 3. refreshPlayer() in instant preview mode (no full MP4) preserves exact labels, tooltips, and instantPreviewBadge
  const seqCase = makeStudioForPlayability({fullHref: null});
  seqCase.studio.view = 'full';
  seqCase.studio.refreshPlayer(idleWatch());
  assert.equal(seqCase.studio.fullButton.textContent, 'Full video');
  assert.equal(seqCase.studio.fullButton.title, 'Play all rendered clips instantaneously in the browser');
  assert.equal(seqCase.studio.continuousExportButton.hidden, false);
  assert.match(seqCase.studio.badge.textContent, /Instant preview/i);
  const cachedRef = seqCase.studio._sequencePlaylistCache?.playlist;
  assert.ok(cachedRef, 'instant preview refresh should populate playlist cache');
  seqCase.studio.refreshPlayer(idleWatch());
  assert.strictEqual(seqCase.studio._sequencePlaylistCache?.playlist, cachedRef, 'repeated refreshPlayer on unchanged state/status reuses memoized playlist');

  // 4. Studio.close() invalidates _sequencePlaylistCache so closed node references are not retained.
  seqCase.studio.historyDialog = {close() {}};
  seqCase.studio.closeShortcutsDialog = () => {};
  seqCase.studio.hideConflictBanner = () => {};
  seqCase.studio.hidePersistenceErrorBanner = () => {};
  seqCase.studio.hideModelPreflightBanner = () => {};
  seqCase.studio.hideSyncNotice = () => {};
  seqCase.studio.hideActivity = () => {};
  seqCase.studio.snapshot = () => ({});
  seqCase.studio.giveBack = () => {};
  seqCase.studio.host.history = {endGroup() {}};
  seqCase.studio.close();
  assert.equal(seqCase.studio._sequencePlaylistCache, null, 'Studio.close() must clear _sequencePlaylistCache');
  seqCase.studio.sequencePlayer?.destroy?.();
});

test('buildSequencePlaylist computes unsliced soundtrack spanStartSec/spanEndSec before clamping to totalDuration', async () => {
  const {computeTrackMixGain} = await import('../../web/h3c_sequence_player.mjs');
  const audioFile = {filename: 'score.wav', subfolder: 'h3_sequences/seq', type: 'output'};

  // 1. Partially rendered sequence: Box 1 (2s) rendered, Box 2 (2s) unrendered; 4s soundtrack with 1s fade-out.
  const partialState = {
    version: 1,
    boxes: [
      {id: 'a', frames: 48, exact: true},
      {id: 'b', frames: 48, exact: true, cut: true},
    ],
    audio_clips: [
      {
        slot: 'audio4',
        file: audioFile,
        start: 0,
        source_start: 0,
        duration: 4,
        in_full_video: true,
        fade_in_sec: 0,
        fade_out_sec: 1,
      },
    ],
  };
  const partialStatus = {
    ok: true,
    boxes: [makeStatusBox('a', 'a.mp4', {frames: 48}), {id: 'b', status: 'pending'}],
  };
  const partialPl = buildSequencePlaylist(partialState, partialStatus, viewUrl);
  assert.equal(partialPl.mode, 'so_far');
  assert.equal(partialPl.totalDuration, 2);
  assert.equal(partialPl.audioTracks.length, 1);
  const partialTrack = partialPl.audioTracks[0];
  assert.equal(partialTrack.windows.length, 1);
  assert.equal(partialTrack.windows[0].outputEndSec, 2);
  assert.equal(partialTrack.spanStartSec, 0);
  assert.equal(partialTrack.spanEndSec, 4);
  // At t=1.5s (0.5s before end of rendered prefix), must NOT prematurely fade out (fade-out starts at 3.0s).
  assert.equal(computeTrackMixGain(partialTrack, partialPl.audioTracks, 1.5), 1);

  // 2. Extended soundtrack clip (duration 6s, fade_out_sec 1.5s) on a 2s fully rendered sequence.
  const extState = {
    version: 1,
    boxes: [{id: 'a', frames: 48, exact: true}],
    audio_clips: [
      {
        slot: 'audio4',
        file: audioFile,
        start: 0,
        source_start: 0,
        duration: 6,
        in_full_video: true,
        fade_in_sec: 0,
        fade_out_sec: 1.5,
      },
    ],
  };
  const extStatus = {ok: true, boxes: [makeStatusBox('a', 'a.mp4', {frames: 48})]};
  const extPl = buildSequencePlaylist(extState, extStatus, viewUrl);
  assert.equal(extPl.totalDuration, 2);
  assert.equal(extPl.audioTracks[0].windows[0].outputEndSec, 2);
  assert.equal(extPl.audioTracks[0].spanStartSec, 0);
  assert.equal(extPl.audioTracks[0].spanEndSec, 6);
  assert.equal(computeTrackMixGain(extPl.audioTracks[0], extPl.audioTracks, 1.5), 1);

  // 3. Partially rendered sequence with box_windows spanning rendered Box 1 (2s) + unrendered Box 2 (2s).
  const boxBoundState = {
    version: 1,
    boxes: [
      {id: 'a', frames: 48, exact: true},
      {id: 'b', frames: 48, exact: true, cut: true},
    ],
    audio_clips: [
      {
        slot: 'audio4',
        file: audioFile,
        start: 0,
        source_start: 0,
        duration: 4,
        in_full_video: true,
        fade_in_sec: 0,
        fade_out_sec: 1,
        box_windows: {
          version: 1,
          source: {file: audioFile},
          placement: {start: 0, source_start: 0, duration: 4},
          by_box: {
            a: {offset: 0, source_start: 0, duration: 2},
            b: {offset: 0, source_start: 2, duration: 2},
          },
        },
      },
    ],
  };
  const boxBoundPl = buildSequencePlaylist(boxBoundState, partialStatus, viewUrl);
  assert.equal(boxBoundPl.totalDuration, 2);
  assert.equal(boxBoundPl.audioTracks[0].spanStartSec, 0);
  assert.equal(boxBoundPl.audioTracks[0].spanEndSec, 4);
  assert.equal(computeTrackMixGain(boxBoundPl.audioTracks[0], boxBoundPl.audioTracks, 1.5), 1);
});

test('findAudioWindow and _findSegmentIndex binary search match linear scan across window edges, tolerance margins, hints, and segment boundaries', () => {
  // Empty arrays return null / -1 safely.
  assert.equal(findAudioWindow([], 1.0, 0.05, 0.15, new Map(), 'a1'), null);
  assert.equal(findAudioWindow(null, 1.0, 0.05, 0.15), null);

  const emptyPlayer = new SequencePlayer({
    mode: 'none', segments: [], audioTracks: [], replacesClipAudio: false,
    totalDuration: 0, totalFrames: 0, renderedBoxes: 0, totalBoxes: 0,
    hasOverlapApprox: false, hasPendingBridge: false, clock: [], key: 'empty',
  });
  assert.equal(emptyPlayer._findSegmentIndex(0), -1);
  assert.equal(emptyPlayer._findSegmentIndex(5), -1);
  emptyPlayer.destroy();

  // Build 40 windows including tightly spaced pairs (0.04s gaps) whose master tolerances (-0.05, +0.15) overlap.
  const windows = [];
  let cursor = 0.25;
  for (let i = 0; i < 40; i++) {
    const dur = 0.35 + (i % 4) * 0.15;
    windows.push({outputStartSec: cursor, outputEndSec: cursor + dur, sourceStartSec: i * 1.0});
    cursor += dur + (i % 3 === 0 ? 0.04 : 0.3);
  }

  const probeTimes = [-1, 0, 0.1, 0.199, 0.2, 0.245, 0.25, cursor + 1];
  for (const w of windows) {
    probeTimes.push(
      w.outputStartSec - 0.06,
      w.outputStartSec - 0.05,
      w.outputStartSec - 0.005,
      w.outputStartSec - 0.0049,
      w.outputStartSec,
      (w.outputStartSec + w.outputEndSec) / 2,
      w.outputEndSec - 0.0051,
      w.outputEndSec - 0.005,
      w.outputEndSec,
      w.outputEndSec + 0.02,
      w.outputEndSec + 0.1499,
      w.outputEndSec + 0.15,
      w.outputEndSec + 0.16,
    );
  }

  const linearFind = (t, lead, tail) => windows.find((w) => t >= w.outputStartSec - lead && t < w.outputEndSec + tail) ?? null;
  const tolerances = [
    [0.05, 0.15],   // _masterAudioOutputTime
    [0.005, -0.005], // _syncAudio
  ];

  for (const [lead, tail] of tolerances) {
    const sortedProbes = [...probeTimes].sort((a, b) => a - b);
    const reverseProbes = [...sortedProbes].reverse();
    const hintMap = new Map();

    // Monotonic forward scan (exercises hint O(1) path)
    for (const t of sortedProbes) {
      assert.strictEqual(
        findAudioWindow(windows, t, lead, tail, hintMap, 'audio1'),
        linearFind(t, lead, tail),
        `forward mismatch at t=${t} (lead=${lead}, tail=${tail})`,
      );
    }
    // Reverse scan (exercises backward fallback from hint, including overlapping tolerance zones)
    for (const t of reverseProbes) {
      assert.strictEqual(
        findAudioWindow(windows, t, lead, tail, hintMap, 'audio1'),
        linearFind(t, lead, tail),
        `reverse mismatch at t=${t} (lead=${lead}, tail=${tail})`,
      );
    }
    // Alternating jump scan
    for (let i = 0; i < sortedProbes.length; i++) {
      const t = sortedProbes[i % 2 === 0 ? i : sortedProbes.length - 1 - i];
      assert.strictEqual(
        findAudioWindow(windows, t, lead, tail, hintMap, 'audio1'),
        linearFind(t, lead, tail),
        `jump mismatch at t=${t} (lead=${lead}, tail=${tail})`,
      );
    }
  }

  // Verify _findSegmentIndex matches linear scan across 100 segments.
  const segments = [];
  let segCursor = 0;
  for (let i = 0; i < 100; i++) {
    const dur = 0.25 + (i % 5) * 0.25;
    segments.push({
      id: `box:s${i}`, kind: 'box', boxId: `s${i}`, clipNumber: i + 1,
      url: `/view/s${i}.mp4`, sourceStartSec: 0, sourceEndSec: dur,
      outputStartSec: segCursor, outputEndSec: segCursor + dur,
      timelineStartFrame: i * 12, timelineFrames: 12, movesTimeline: true,
    });
    segCursor += dur;
  }
  const segPlayer = new SequencePlayer({
    mode: 'full', segments, audioTracks: [], replacesClipAudio: false,
    totalDuration: segCursor, totalFrames: 1200, renderedBoxes: 100, totalBoxes: 100,
    hasOverlapApprox: false, hasPendingBridge: false, clock: [], key: 'segs-100',
  });
  const linearSegIdx = (sec) => {
    const clamped = Math.max(0, Math.min(segCursor, sec));
    for (let i = 0; i < segments.length; i++) {
      if (clamped >= segments[i].outputStartSec && clamped < segments[i].outputEndSec) return i;
    }
    return segments.length - 1;
  };
  const segProbes = [-2, 0, segCursor, segCursor + 5];
  for (const s of segments) {
    segProbes.push(s.outputStartSec, s.outputStartSec + 1e-6, (s.outputStartSec + s.outputEndSec) / 2, s.outputEndSec - 1e-6, s.outputEndSec);
  }
  for (const t of segProbes) {
    assert.equal(segPlayer._findSegmentIndex(t), linearSegIdx(t), `segment mismatch at t=${t}`);
  }
  segPlayer.destroy();
});

test('SequencePlayer avoids redundant audio media property writes over 600 steady-state 60Hz ticks while updating fade ramps and mix changes', () => {
  const prevAudioCtx = globalThis.AudioContext;
  const prevWebkit = globalThis.webkitAudioContext;
  delete globalThis.AudioContext;
  delete globalThis.webkitAudioContext;
  useFakeClock(10000);
  try {
    const makeTrackPlaylist = (audioClips, keySuffix) => {
      const state = {
        version: 1,
        boxes: [{id: 'a', frames: 240, exact: true}], // 10s
        audio_clips: audioClips,
      };
      const status = {
        ok: true,
        boxes: [makeStatusBox('a', 'a.mp4', {frames: 240})],
      };
      const pl = buildSequencePlaylist(state, status, viewUrl);
      return {...pl, key: `${pl.key}|${keySuffix}`};
    };

    const steadyPl = makeTrackPlaylist([
      {slot: 'audio1', file: {filename: 'a1.wav'}, start: 0, source_start: 0, duration: 10, in_full_video: true, gain_db: -3},
      {slot: 'audio2', file: {filename: 'a2.wav'}, start: 0, source_start: 0, duration: 10, in_full_video: true, gain_db: 0},
    ], 'steady');

    const player = new SequencePlayer(steadyPl);
    const [v0] = player.root.querySelectorAll('video');
    const audios = player.root.querySelectorAll('audio');
    assert.equal(audios.length, 2);
    v0.readyState = 4;
    for (const a of audios) a.readyState = 4;

    const counts = {playbackRate: 0, muted: 0, volume: 0};
    for (const a of audios) {
      let _rate = a.playbackRate;
      let _muted = a.muted;
      let _vol = a.volume;
      Object.defineProperty(a, 'playbackRate', {
        configurable: true,
        get() { return _rate; },
        set(v) { counts.playbackRate += 1; _rate = v; },
      });
      Object.defineProperty(a, 'muted', {
        configurable: true,
        get() { return _muted; },
        set(v) { counts.muted += 1; _muted = v; },
      });
      Object.defineProperty(a, 'volume', {
        configurable: true,
        get() { return _vol; },
        set(v) { counts.volume += 1; _vol = v; },
      });
    }

    player.play();
    // Reset counters after initial play() setup.
    counts.playbackRate = 0;
    counts.muted = 0;
    counts.volume = 0;

    // 600 steady-state 60Hz ticks (10 seconds at 60Hz).
    const dt = 1000 / 60;
    for (let tick = 1; tick <= 600; tick++) {
      const t = Math.min(9.9, (tick / 600) * 9.9);
      v0.currentTime = t;
      for (const a of audios) a.currentTime = t;
      stepRaf(dt);
    }
    assert.equal(counts.playbackRate, 0, 'no redundant playbackRate writes during steady 60Hz playback');
    assert.equal(counts.muted, 0, 'no redundant muted writes during steady 60Hz playback');
    assert.equal(counts.volume, 0, 'no redundant volume writes during steady 60Hz playback');

    // Mix changes (volume, muted, playbackRate, updatePlaylist) invalidate cache and apply immediately.
    player.volume = 0.5;
    assert.ok(counts.volume > 0, 'volume change writes immediately');
    player.muted = true;
    assert.ok(counts.muted > 0, 'mute change writes immediately');
    player.muted = false;
    player.playbackRate = 1.5;
    assert.ok(counts.playbackRate > 0, 'playbackRate change writes immediately');
    counts.playbackRate = 0;
    counts.muted = 0;
    counts.volume = 0;
    stepRaf(dt);
    assert.equal(counts.playbackRate + counts.muted + counts.volume, 0, 'steady tick after mix change stays silent');

    // Update playlist to add fade-in (1s) and fade-out (1s) on audio1 while audio2 stays flat.
    const fadePl = makeTrackPlaylist([
      {slot: 'audio1', file: {filename: 'a1.wav'}, start: 0, source_start: 0, duration: 10, in_full_video: true, gain_db: 0, fade_in_sec: 1, fade_out_sec: 1},
      {slot: 'audio2', file: {filename: 'a2.wav'}, start: 0, source_start: 0, duration: 10, in_full_video: true, gain_db: 0},
    ], 'fade');
    player.volume = 1;
    player.playbackRate = 1;
    player.updatePlaylist(fadePl);
    player.seek(0);

    counts.playbackRate = 0;
    counts.muted = 0;
    counts.volume = 0;

    // Fade-in region [0..1s]: volume updates smoothly while playbackRate and muted stay unwritten.
    const fadeInSamples = [];
    for (let i = 1; i <= 10; i++) {
      const t = i * 0.1;
      v0.currentTime = t;
      for (const a of audios) a.currentTime = t;
      stepRaf(dt);
      fadeInSamples.push(audios[0].volume);
    }
    assert.equal(counts.playbackRate, 0, 'fade ramp does not rewrite playbackRate');
    assert.equal(counts.muted, 0, 'fade ramp does not rewrite muted');
    assert.ok(counts.volume >= 8, `expected smooth volume updates during fade-in, got ${counts.volume}`);
    assert.ok(Math.abs(fadeInSamples[4] - 0.5) < 0.02, `expected ~0.5 at fade-in midpoint, got ${fadeInSamples[4]}`);
    assert.ok(Math.abs(fadeInSamples[9] - 1.0) < 0.02, `expected ~1.0 at fade-in end, got ${fadeInSamples[9]}`);

    // Flat sustain region [2..8s]: no redundant writes even though track has fades.
    v0.currentTime = 2.0;
    for (const a of audios) a.currentTime = 2.0;
    stepRaf(dt);
    counts.volume = 0;
    for (let i = 1; i <= 30; i++) {
      const t = 2.0 + i * 0.2;
      v0.currentTime = t;
      for (const a of audios) a.currentTime = t;
      stepRaf(dt);
    }
    assert.equal(counts.volume, 0, 'flat sustain region between fades skips redundant volume writes');

    // Fade-out region [9..10s]: volume ramps smoothly down to 0.
    const fadeOutSamples = [];
    for (let i = 1; i <= 9; i++) {
      const t = 9.0 + i * 0.1;
      v0.currentTime = t;
      for (const a of audios) a.currentTime = t;
      stepRaf(dt);
      fadeOutSamples.push(audios[0].volume);
    }
    assert.ok(counts.volume >= 8, `expected smooth volume updates during fade-out, got ${counts.volume}`);
    assert.ok(Math.abs(fadeOutSamples[4] - 0.5) < 0.02, `expected ~0.5 at fade-out midpoint, got ${fadeOutSamples[4]}`);
    assert.ok(fadeOutSamples[8] < fadeOutSamples[0], 'fade-out decreases monotonically');

    // Exact 0 at end of fade-out is written even if previous value was tiny.
    player._applyAudioMixAt(9.99999);
    player._applyAudioMixAt(10.0);
    assert.equal(audios[0].volume, 0, 'exact 0 is written at end of fade-out');

    player.destroy();
  } finally {
    restoreClock();
    if (prevAudioCtx !== undefined) globalThis.AudioContext = prevAudioCtx;
    if (prevWebkit !== undefined) globalThis.webkitAudioContext = prevWebkit;
  }
});


