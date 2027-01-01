import test from 'node:test';
import assert from 'node:assert/strict';

import { installDom } from '../web/fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import * as tracks from '../../web/h3c_tracks.mjs';
import { resolveSequenceMatchFrame } from '../../web/h3c_frame_capture.mjs';

function setupDom() {
  installDom();
  const body = document.createElement('body');
  const docEl = document.createElement('html');
  document.body = body;
  document.documentElement = docEl;

  const proto = Object.getPrototypeOf(document.createElement('div'));
  proto.focus ??= function focus() { document.activeElement = this; };
  proto.blur ??= function blur() { if (document.activeElement === this) document.activeElement = null; };
  proto.showModal ??= function showModal() { this.open = true; };
  proto.close ??= function close() {
    this.open = false;
    this.dispatchEvent({ type: 'close', bubbles: false });
  };
  proto.getBoundingClientRect ??= () => ({ left: 0, top: 0, right: 640, bottom: 360, width: 640, height: 360 });
  proto.matches ??= function matches(selector) {
    const tag = this.tagName?.toLowerCase() ?? '';
    return selector.split(',').some((raw) => {
      const s = raw.trim();
      if (!s) return false;
      if (s.startsWith('.')) return Boolean(this.classList?.contains(s.slice(1)));
      return tag === s.toLowerCase();
    });
  };

  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => {
    const node = origCreate(tag);
    const lower = String(tag).toLowerCase();
    if (lower === 'video' || lower === 'audio') {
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
      node.duration = 4;
      node.seeking = false;
      node.readyState = 2;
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
    if (lower === 'canvas') {
      node.width = 640;
      node.height = 360;
      const ops = [];
      node._ops = ops;
      const ctx = {
        save() { ops.push(['save']); },
        restore() { ops.push(['restore']); },
        clearRect(...a) { ops.push(['clearRect', ...a]); },
        drawImage(...a) { ops.push(['drawImage', ...a]); },
        translate(...a) { ops.push(['translate', ...a]); },
        rotate(...a) { ops.push(['rotate', ...a]); },
        scale(...a) { ops.push(['scale', ...a]); },
        setTransform(...a) { ops.push(['setTransform', ...a]); },
      };
      node.getContext = () => ctx;
    }
    return node;
  };
}

setupDom();

const { resolvePrecedingLeadIn, openTakeCompare, closeActiveTakeCompare } = await import('../../web/h3c_take_compare.mjs');
const { Studio } = await import('../../web/h3c_studio.mjs');

const mediaFile = (filename) => ({ filename, subfolder: 'h3_sequences/s1', type: 'output' });
const viewUrl = (file) => `/view/${file?.filename ?? file}`;

test('projectClipFrame and resolveSequenceMatchFrame project reversed, 2x speed, trimmed, raw, and stacked clips accurately', () => {
  // 1. Reversed 48f exact clip & 2x speed 96f exact clip in Full Sequence and Take views
  const state = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'rev48', frames: 48, exact: true, reverse: true, prompt: 'Reversed 48f' },
      { id: 'spd96', frames: 96, exact: true, cut: true, speed: 2, prompt: '2x speed 96f' },
      { id: 'combo', frames: 64, exact: true, cut: true, trim_in: 8, trim_out: 56, speed: 2, reverse: true, prompt: 'Trimmed rev 2x' },
    ],
  }));
  const status = {
    boxes: [
      { id: 'rev48', status: 'done', has_video: true, frames: 48, video: mediaFile('rev48.mp4') },
      { id: 'spd96', status: 'done', has_video: true, frames: 96, video: mediaFile('spd96.mp4') },
      { id: 'combo', status: 'done', has_video: true, frames: 64, video: mediaFile('combo.mp4') },
    ],
  };

  // Full Sequence view: rev48 starts at timelineFrame 0, visibleFrame = 5 -> sourceFrame = 47 - 5 = 42
  const fullRev = resolveSequenceMatchFrame(state, { status, view: 'full', timelineFrame: 5 });
  assert.equal(fullRev.boxId, 'rev48');
  assert.equal(fullRev.visibleFrame, 5);
  assert.equal(fullRev.sourceFrame, 42);

  // Full Sequence view: spd96 starts at timelineFrame 48, visibleFrame = 30 -> sourceFrame = 60
  const fullSpd = resolveSequenceMatchFrame(state, { status, view: 'full', timelineFrame: 48 + 30 });
  assert.equal(fullSpd.boxId, 'spd96');
  assert.equal(fullSpd.visibleFrame, 30);
  assert.equal(fullSpd.sourceFrame, 60);

  // Single-clip stacked take view keeps outputFrame linear in [0, visible - 1] while resolving true sourceFrame
  const stackedRev = resolveSequenceMatchFrame(state, {
    status,
    view: 'take',
    activeBoxId: 'rev48',
    stacked: true,
    outputFrame: 5,
  });
  assert.equal(stackedRev.visibleFrame, 5);
  assert.equal(stackedRev.outputFrame, 5);
  assert.equal(stackedRev.sourceFrame, 42);

  const stackedSpd = resolveSequenceMatchFrame(state, {
    status,
    view: 'take',
    activeBoxId: 'spd96',
    stacked: true,
    outputFrame: 30,
  });
  assert.equal(stackedSpd.visibleFrame, 30);
  assert.equal(stackedSpd.outputFrame, 30);
  assert.equal(stackedSpd.sourceFrame, 60);

  // Single-clip raw (unstacked) take view maps raw mediaFrame back to timeline visibleFrame
  const rawSpd = resolveSequenceMatchFrame(state, {
    status,
    view: 'take',
    activeBoxId: 'spd96',
    stacked: false,
    outputFrame: 60,
  });
  assert.equal(rawSpd.sourceFrame, 60);
  assert.equal(rawSpd.outputFrame, 60);
  assert.equal(rawSpd.visibleFrame, 30);

  const rawRev = resolveSequenceMatchFrame(state, {
    status,
    view: 'take',
    activeBoxId: 'rev48',
    stacked: false,
    outputFrame: 42,
  });
  assert.equal(rawRev.sourceFrame, 42);
  assert.equal(rawRev.visibleFrame, 5);

  // Trimmed [8, 56), reverse + 2x speed: visible = 24, visibleOffset = 4 -> 55 - 8 = 47
  const comboProj = model.projectClipFrame(state, 2, { visibleOffset: 4, stacked: true });
  assert.equal(comboProj.visibleFrame, 4);
  assert.equal(comboProj.outputFrame, 4);
  assert.equal(comboProj.sourceFrame, 47);

  // Non-exact reversed 48f clip snaps to 56f; inclusive=true gives 50, inclusive=false gives 51
  const snappedState = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [{ id: 'snap48', frames: 48, reverse: true, prompt: 'Snapped rev 48' }],
  }));
  assert.equal(model.projectClipFrame(snappedState, 0, { visibleOffset: 5, inclusive: true }).sourceFrame, 50);
  assert.equal(model.projectClipFrame(snappedState, 0, { visibleOffset: 5, inclusive: false }).sourceFrame, 51);

  // Bridge-adjacent retimed clips: view === 'bridge', insert_bridge, and edit_bridge project underlyingClipFrame
  // Clip 1: 48f exact reversed (trim_in=0, visible=48; visibleOffset 0 -> source 47, visibleOffset 47 -> source 0)
  // Clip 2: 96f exact 2x speed (trim_in=8, trim_out=88, visible=40; visibleOffset 0 -> source 8, visibleOffset 4 -> source 16)
  const editBridgeState = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'b1', frames: 48, exact: true, reverse: true, prompt: 'Rev before' },
      { id: 'b2', frames: 96, exact: true, cut: true, trim_in: 8, trim_out: 88, speed: 2, prompt: '2x after' },
    ],
    bridges: [{ before: 'b2', mode: 'edit', left: 8, right: 8, frames: 16 }],
  }));
  const editBridgeStatus = {
    boxes: [
      { id: 'b1', status: 'done', has_video: true, frames: 48, video: mediaFile('b1.mp4') },
      { id: 'b2', status: 'done', has_video: true, frames: 96, video: mediaFile('b2.mp4') },
    ],
    bridges: [{ box: 'b2', status: 'done', has_video: true, frames: 16, video: mediaFile('br_edit.mp4') }],
  };
  // Standalone bridge view ('edit' mode): left side (bridgeFrame=2 => prevVis 48 - 8 + 2 = 42 => rev source 47 - 42 = 5)
  const brEditLeft = resolveSequenceMatchFrame(editBridgeState, {
    status: editBridgeStatus,
    view: 'bridge',
    activeBridgeBeforeId: 'b2',
    outputFrame: 2,
  });
  assert.equal(brEditLeft.kind, 'bridge');
  assert.equal(brEditLeft.underlyingBoxId, 'b1');
  assert.equal(brEditLeft.underlyingClipFrame, 5);
  // Standalone bridge view ('edit' mode): right side (bridgeFrame=12 => offset 4 in 2x clip => 8 + 4*2 = 16)
  const brEditRight = resolveSequenceMatchFrame(editBridgeState, {
    status: editBridgeStatus,
    view: 'bridge',
    activeBridgeBeforeId: 'b2',
    outputFrame: 12,
  });
  assert.equal(brEditRight.kind, 'bridge');
  assert.equal(brEditRight.underlyingBoxId, 'b2');
  assert.equal(brEditRight.underlyingClipFrame, 16);

  // Full sequence edit_bridge: timelineFrame 42 (before seam 48) => visibleOffset 42 in rev b1 => source 5
  const fullEditLeft = resolveSequenceMatchFrame(editBridgeState, {
    status: editBridgeStatus,
    view: 'full',
    timelineFrame: 42,
  });
  assert.equal(fullEditLeft.kind, 'bridge');
  assert.equal(fullEditLeft.underlyingBoxId, 'b1');
  assert.equal(fullEditLeft.underlyingClipFrame, 5);
  // Full sequence edit_bridge: timelineFrame 52 (after seam 48) => visibleOffset 4 in 2x b2 => source 16
  const fullEditRight = resolveSequenceMatchFrame(editBridgeState, {
    status: editBridgeStatus,
    view: 'full',
    timelineFrame: 52,
  });
  assert.equal(fullEditRight.kind, 'bridge');
  assert.equal(fullEditRight.underlyingBoxId, 'b2');
  assert.equal(fullEditRight.underlyingClipFrame, 16);

  // Insert bridge: first half maps to last visible frame of reversed i1 (source 0); second half maps to first visible frame of reversed i2 (source 47)
  const insertBridgeState = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'i1', frames: 48, exact: true, reverse: true, prompt: 'Rev before' },
      { id: 'i2', frames: 48, exact: true, cut: true, reverse: true, prompt: 'Rev after' },
    ],
    bridges: [{ before: 'i2', mode: 'insert', frames: 16 }],
  }));
  const insertBridgeStatus = {
    boxes: [
      { id: 'i1', status: 'done', has_video: true, frames: 48, video: mediaFile('i1.mp4') },
      { id: 'i2', status: 'done', has_video: true, frames: 48, video: mediaFile('i2.mp4') },
    ],
    bridges: [{ box: 'i2', status: 'done', has_video: true, frames: 16, video: mediaFile('br_ins.mp4') }],
  };
  // Standalone insert bridge view
  const brInsFirst = resolveSequenceMatchFrame(insertBridgeState, {
    status: insertBridgeStatus,
    view: 'bridge',
    activeBridgeBeforeId: 'i2',
    outputFrame: 2,
  });
  assert.equal(brInsFirst.underlyingBoxId, 'i1');
  assert.equal(brInsFirst.underlyingClipFrame, 0);
  const brInsSecond = resolveSequenceMatchFrame(insertBridgeState, {
    status: insertBridgeStatus,
    view: 'bridge',
    activeBridgeBeforeId: 'i2',
    outputFrame: 10,
  });
  assert.equal(brInsSecond.underlyingBoxId, 'i2');
  assert.equal(brInsSecond.underlyingClipFrame, 47);

  // Full sequence insert_bridge (i1 occupies output 0..47, insert bridge occupies output 48..63)
  const fullInsFirst = resolveSequenceMatchFrame(insertBridgeState, {
    status: insertBridgeStatus,
    view: 'full',
    outputFrame: 50,
  });
  assert.equal(fullInsFirst.kind, 'bridge');
  assert.equal(fullInsFirst.underlyingBoxId, 'i1');
  assert.equal(fullInsFirst.underlyingClipFrame, 0);
  const fullInsSecond = resolveSequenceMatchFrame(insertBridgeState, {
    status: insertBridgeStatus,
    view: 'full',
    outputFrame: 58,
  });
  assert.equal(fullInsSecond.kind, 'bridge');
  assert.equal(fullInsSecond.underlyingBoxId, 'i2');
  assert.equal(fullInsSecond.underlyingClipFrame, 47);
});

test('resolvePrecedingLeadIn skips disabled clips in single-track and multi-track timelines and projects retimed windows', () => {
  // Single-track: Clip 1 (96f @ 2x), Clip 2 (disabled), Clip 3 (target)
  const singleState = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'c1', frames: 96, exact: true, speed: 2, prompt: 'Clip 1 2x' },
      { id: 'c2', frames: 48, exact: true, cut: true, disabled: true, prompt: 'Clip 2 disabled' },
      { id: 'c3', frames: 48, exact: true, cut: true, prompt: 'Clip 3' },
    ],
  }));
  const singleEditor = {
    state: singleState,
    selected: 2,
    box: () => singleState.boxes[2],
    status: {
      boxes: [
        { id: 'c1', status: 'done', has_video: true, frames: 96, video: mediaFile('c1.mp4') },
        { id: 'c2', status: 'done', has_video: true, frames: 48, video: mediaFile('c2.mp4') },
        { id: 'c3', status: 'done', has_video: true, frames: 48, video: mediaFile('c3.mp4') },
      ],
    },
    host: { viewUrl },
  };
  const lead = resolvePrecedingLeadIn(singleEditor, { kind: 'box', panel: { list: { box: 'c3' } } }, { leadInSec: 1.0 });
  assert.equal(lead.available, true);
  assert.equal(lead.clipNumber, 1);
  assert.equal(lead.boxId, 'c1');
  assert.equal(lead.startSec, 2.0);
  assert.equal(lead.endSec, 4.0);
  assert.equal(lead.durationSec, 1.0);
  assert.equal(lead.speed, 2);
  assert.equal(lead.reverse, false);

  // Multi-track: V1 has c1 (reversed + trimmed), c2 (disabled), c3 (target)
  const multiState = model.parseState(JSON.stringify({
    version: 1,
    requires: ['tracks-1', 'clip-edits-1'],
    tracks: [{ id: 'v1', name: 'V1' }, { id: 'v2', name: 'V2' }],
    boxes: [
      { id: 'c1', track: 'v1', start: 0, frames: 96, exact: true, trim_in: 12, trim_out: 84, speed: 2, reverse: true, prompt: 'Rev 2x' },
      { id: 'c2', track: 'v1', start: 36, frames: 48, exact: true, cut: true, disabled: true, prompt: 'Disabled' },
      { id: 'c3', track: 'v1', start: 84, frames: 48, exact: true, cut: true, prompt: 'Target' },
    ],
  }));
  const multiEditor = {
    state: multiState,
    selected: 2,
    box: () => multiState.boxes[2],
    status: {
      boxes: [
        { id: 'c1', status: 'done', has_video: true, frames: 96, video: mediaFile('c1_rev.mp4') },
        { id: 'c2', status: 'done', has_video: true, frames: 48, video: mediaFile('c2.mp4') },
        { id: 'c3', status: 'done', has_video: true, frames: 48, video: mediaFile('c3.mp4') },
      ],
    },
    host: { viewUrl },
  };
  const revLead = resolvePrecedingLeadIn(multiEditor, { kind: 'box', panel: { list: { box: 'c3' } } }, { leadInSec: 1.0 });
  assert.equal(revLead.available, true);
  assert.equal(revLead.clipNumber, 1);
  assert.equal(revLead.boxId, 'c1');
  // Reversed clip trailing 1.0s at 2x consumes 2.0 source seconds ending at trim_in (0.5s): [0.5s, 2.5s]
  assert.equal(revLead.startSec, 0.5);
  assert.equal(revLead.endSec, 2.5);
  assert.equal(revLead.durationSec, 1.0);
  assert.equal(revLead.speed, 2);
  assert.equal(revLead.reverse, true);

  // Stacked preceding clip stays linear in stacked output space with speed=1, reverse=false
  const stackedEditor = {
    state: singleState,
    selected: 2,
    box: () => singleState.boxes[2],
    status: {
      boxes: [
        { id: 'c1', status: 'done', has_video: true, frames: 96, video: mediaFile('c1.mp4'), stack: { file: mediaFile('c1_stack.mp4'), frames: 48 } },
        { id: 'c2', status: 'done', has_video: true, frames: 48, video: mediaFile('c2.mp4') },
        { id: 'c3', status: 'done', has_video: true, frames: 48, video: mediaFile('c3.mp4') },
      ],
    },
    host: { viewUrl },
  };
  const stackedLead = resolvePrecedingLeadIn(stackedEditor, { kind: 'box', panel: { list: { box: 'c3' } } }, { leadInSec: 1.0 });
  assert.equal(stackedLead.available, true);
  assert.equal(stackedLead.speed, 1);
  assert.equal(stackedLead.reverse, false);
  assert.equal(stackedLead.startSec, 1.0);
  assert.equal(stackedLead.endSec, 2.0);
  assert.equal(stackedLead.durationSec, 1.0);
});

test('TakeCompareModal plays retimed lead-in at clip playbackRate and steps reversed lead-in backward into the cut', () => {
  const realRaf = globalThis.requestAnimationFrame;
  const realCancel = globalThis.cancelAnimationFrame;
  const realPerfNow = performance.now.bind(performance);
  let now = 2000;
  let seq = 0;
  const queue = new Map();
  globalThis.requestAnimationFrame = (cb) => { const id = ++seq; queue.set(id, cb); return id; };
  globalThis.cancelAnimationFrame = (id) => { queue.delete(id); };
  performance.now = () => now;
  const tickRaf = (ms) => {
    now += ms;
    const batch = [...queue.entries()];
    queue.clear();
    for (const [, cb] of batch) cb(now);
  };

  const makeTake = (n) => ({
    ...(n > 0 ? { folder: `takes/t${n}` } : {}),
    created: `2026-12-30T10:0${n}:00`,
    seed: 100 + n,
    usable: true,
    why: '',
    video: mediaFile(`take_${n}.mp4`),
    generation: { width: 1280, height: 720, frames: 48, fps: 24 },
  });

  try {
    // 1. Forward 2x speed lead-in
    const fwdState = model.parseState(JSON.stringify({
      version: 1,
      requires: ['clip-edits-1'],
      boxes: [
        { id: 'c1', frames: 96, exact: true, speed: 2, prompt: '2x clip' },
        { id: 'c2', frames: 48, exact: true, cut: true, prompt: 'Compare clip' },
      ],
    }));
    const fwdEditor = {
      state: fwdState,
      selected: 1,
      box: () => fwdState.boxes[1],
      status: {
        boxes: [
          { id: 'c1', status: 'done', has_video: true, frames: 96, video: mediaFile('c1.mp4') },
          { id: 'c2', status: 'done', has_video: true, frames: 48, video: mediaFile('c2.mp4') },
        ],
      },
      host: { viewUrl },
    };
    const takePart = { in_use: makeTake(0), takes: [makeTake(1)] };
    const fwdList = { found: { box: takePart }, box: 'c2' };
    const section = {
      kind: 'box',
      panel: { editor: fwdEditor, list: fwdList, viewUrl },
      root: document.body,
    };
    const modalFwd = openTakeCompare(section, { part: takePart, leadIn: true, leadInSec: 1.0 });
    assert.ok(modalFwd, 'expected TakeCompareModal to open for forward retimed lead-in');
    modalFwd.play();
    assert.equal(modalFwd.inLeadInPhase, true);
    assert.equal(modalFwd.leadVideoA.playbackRate, 2);
    assert.equal(modalFwd.leadVideoB.playbackRate, 2);
    assert.equal(modalFwd.leadVideoA.currentTime, 2.0);
    // Mid-way through 2.0s..4.0s at 2x speed => cursorSec = 0.5s
    modalFwd.leadVideoA.currentTime = 3.0;
    modalFwd.syncFromMedia();
    assert.ok(Math.abs(modalFwd.cursorSec - 0.5) < 1e-6);
    modalFwd.close();

    // 2. Reversed 2x speed lead-in steps backward from endSec (2.5s) down to startSec (0.5s) then enters take phase
    const revState = model.parseState(JSON.stringify({
      version: 1,
      requires: ['clip-edits-1'],
      boxes: [
        { id: 'c1', frames: 96, exact: true, trim_in: 12, trim_out: 84, speed: 2, reverse: true, prompt: 'Rev 2x' },
        { id: 'c2', frames: 48, exact: true, cut: true, prompt: 'Compare clip' },
      ],
    }));
    const revEditor = {
      state: revState,
      selected: 1,
      box: () => revState.boxes[1],
      status: {
        boxes: [
          { id: 'c1', status: 'done', has_video: true, frames: 96, video: mediaFile('c1_rev.mp4') },
          { id: 'c2', status: 'done', has_video: true, frames: 48, video: mediaFile('c2.mp4') },
        ],
      },
      host: { viewUrl },
    };
    const revSection = {
      kind: 'box',
      panel: { editor: revEditor, list: fwdList, viewUrl },
      root: document.body,
    };
    const modalRev = openTakeCompare(revSection, { part: takePart, leadIn: true, leadInSec: 1.0 });
    assert.ok(modalRev, 'expected TakeCompareModal to open for reversed retimed lead-in');
    assert.equal(modalRev.leadVideoA.currentTime, 2.5);
    modalRev.play();
    assert.equal(modalRev.inLeadInPhase, true);
    // Regression: syncFromMedia() must not race with _leadReverseStepper when leadVideoA.currentTime is stale (e.g. 0 before loadedmetadata seek commits)
    modalRev.leadVideoA.currentTime = 0;
    modalRev.syncFromMedia();
    assert.equal(modalRev.inLeadInPhase, true, 'syncFromMedia must not prematurely exit lead-in while _leadReverseStepper is running');
    assert.equal(modalRev.cursorSec, 0, 'syncFromMedia must not jitter cursorSec while _leadReverseStepper is running');
    // Step 500ms at 2x reverse => 1.0 source second backward: 2.5s -> 1.5s, cursorSec = 0.5s
    tickRaf(500);
    assert.ok(Math.abs(modalRev.leadVideoA.currentTime - 1.5) < 1e-5);
    assert.ok(Math.abs(modalRev.leadVideoB.currentTime - 1.5) < 1e-5);
    assert.ok(Math.abs(modalRev.cursorSec - 0.5) < 1e-5);
    // Step another 600ms => reaches 0.5s and transitions into Take A/B phase
    tickRaf(600);
    assert.equal(modalRev.inLeadInPhase, false);
    assert.equal(modalRev.videoA.paused, false);
    modalRev.close();
  } finally {
    closeActiveTakeCompare();
    globalThis.requestAnimationFrame = realRaf;
    globalThis.cancelAnimationFrame = realCancel;
    performance.now = realPerfNow;
  }
});

test('tracks.isClipVisibleAtFrame and syncStageMaskPreview hide masks on disabled and occluded clips in Full Sequence mode', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    requires: ['tracks-1', 'clip-edits-1'],
    tracks: [{ id: 'v1', name: 'V1' }, { id: 'v2', name: 'V2' }],
    boxes: [
      {
        id: 'c1',
        track: 'v1',
        start: 0,
        frames: 48,
        exact: true,
        prompt: 'Base clip',
        patches: [{
          id: 'p1',
          kind: 'ai_chunk',
          in_frame: 0,
          out_frame: 48,
          spatial_mask: { file: mediaFile('mask.png') },
        }],
      },
      {
        id: 'c2',
        track: 'v2',
        start: 10,
        frames: 20,
        exact: true,
        cut: true,
        prompt: 'Cutaway on V2',
      },
    ],
  }));
  const dur = (_item, i) => model.visibleFrames(state, i);
  assert.equal(tracks.isClipVisibleAtFrame(state, 'c1', 5, dur), true);
  assert.equal(tracks.isClipVisibleAtFrame(state, 'c1', 15, dur), false);
  assert.equal(tracks.isClipVisibleAtFrame(state, 'c2', 15, dur), true);
  assert.equal(tracks.isClipVisibleAtFrame(state, 'c1', 35, dur), true);

  let playhead = 5;
  let hideCalls = 0;
  let drawCalls = 0;
  const stageVideo = document.createElement('video');
  stageVideo.dataset = { view: 'full' };
  const fakeImg = { naturalWidth: 640, naturalHeight: 360 };
  const fakeStudio = {
    view: 'full',
    stageMaskPreview: document.createElement('canvas'),
    inspectorTarget: { boxId: 'c1', patchId: 'p1' },
    host: {
      editor: {
        state,
        selected: 0,
        selectedPatchId: 'p1',
      },
    },
    _hasActiveStageOverlay: () => false,
    _canShowStageMaskPreview: () => true,
    _stageMaskImageCache: new Map([['output:h3_sequences/s1:mask.png', fakeImg]]),
    _stageMaskInFlight: new Map(),
    _stageMaskTargetVideo: () => stageVideo,
    _stageMaskPreviewDims: () => ({ width: 640, height: 360 }),
    _isSequenceMounted: () => true,
    _resolveStageMaskClipSpan: () => ({ box: state.boxes[0], boxIndex: 0, clipStart: 0, visible: 48 }),
    currentPlayheadFrame: () => playhead,
    _hideStageMaskPreview: () => { hideCalls += 1; },
    _drawStageMaskPreview: () => { drawCalls += 1; },
  };

  // Frame 5: c1 is visible -> draws mask
  Studio.prototype.syncStageMaskPreview.call(fakeStudio);
  assert.equal(drawCalls, 1);
  assert.equal(hideCalls, 0);

  // Frame 15: c1 is occluded by V2 cutaway c2 -> hides mask
  playhead = 15;
  Studio.prototype.syncStageMaskPreview.call(fakeStudio);
  assert.equal(drawCalls, 1);
  assert.equal(hideCalls, 1);

  // Frame 35: c1 is visible again -> draws mask
  playhead = 35;
  Studio.prototype.syncStageMaskPreview.call(fakeStudio);
  assert.equal(drawCalls, 2);
  assert.equal(hideCalls, 1);

  // Disable c1 -> hides mask even at frame 5
  state.boxes[0].disabled = true;
  assert.equal(tracks.isClipVisibleAtFrame(state, 'c1', 5, dur), false);
  playhead = 5;
  Studio.prototype.syncStageMaskPreview.call(fakeStudio);
  assert.equal(drawCalls, 2);
  assert.equal(hideCalls, 2);
});

test('Stage shuttle(-1) steps reversed and speed-ramped trimmed clips in timeline order, clamps to trim bounds, and reaches -4x speed', () => {
  const realSetInterval = globalThis.setInterval;
  const realClearInterval = globalThis.clearInterval;
  const intervals = new Map();
  let nextId = 1;
  globalThis.setInterval = (fn, ms) => {
    const id = nextId++;
    const handle = { id, fn, ms, unref() {} };
    intervals.set(id, handle);
    return handle;
  };
  globalThis.clearInterval = (handle) => {
    if (handle?.id != null) intervals.delete(handle.id);
  };

  try {
    // 1. Reversed trimmed clip: trim_in = 12 (0.5s), trim_out = 60 (2.5s), speed = 1, reverse = true
    const revState = model.parseState(JSON.stringify({
      version: 1,
      requires: ['clip-edits-1'],
      boxes: [{ id: 'r1', frames: 72, exact: true, trim_in: 12, trim_out: 60, reverse: true, prompt: 'Rev trimmed' }],
    }));
    const revVideo = document.createElement('video');
    revVideo.dataset = { view: 'take', box: 'r1', stacked: '0' };
    revVideo.duration = 3.0;
    revVideo.currentTime = 1.5; // middle of [0.5s, 2.5s]

    const studioRev = {
      playbackRate: 1,
      shuttleSpeed: 0,
      _reverseTimer: null,
      host: { editor: { state: revState } },
      isTimelineExpanded: () => false,
      activePlayer: () => ({ kind: 'video', video: revVideo }),
      _mediaOf: (a) => a?.video ?? null,
      _effectivePlaybackRate: () => 1,
      _clearRegionPlayback: () => {},
      _stopReverseShuttle: Studio.prototype._stopReverseShuttle,
      _clipRetimeFor: Studio.prototype._clipRetimeFor,
      _videoRetimeFor: Studio.prototype._videoRetimeFor,
      _videoPlaybackRate: Studio.prototype._videoPlaybackRate,
      syncPlayhead: () => {},
      syncTransport: () => {},
    };

    // Press J once (-1x): moves backward in timeline order => currentTime increases by +1/24s
    Studio.prototype.shuttle.call(studioRev, -1);
    assert.equal(studioRev.shuttleSpeed, -1);
    assert.ok(Math.abs(revVideo.currentTime - (1.5 + 1 / 24)) < 1e-6);
    assert.equal(studioRev._reverseTimer.ms, 42);

    // Press J second time (-2x)
    Studio.prototype.shuttle.call(studioRev, -1);
    assert.equal(studioRev.shuttleSpeed, -2);
    assert.equal(studioRev._reverseTimer.ms, 21);

    // Press J third time (-4x): uses framesPerTick = 2 at 21ms interval (~95.2 fps = -4x)
    const before4x = revVideo.currentTime;
    Studio.prototype.shuttle.call(studioRev, -1);
    assert.equal(studioRev.shuttleSpeed, -4);
    assert.ok(Math.abs(revVideo.currentTime - (before4x + 2 / 24)) < 1e-6);
    assert.equal(studioRev._reverseTimer.ms, 21);

    // Drive timer until trim-in boundary (source maxTime = trim_out / 24 = 2.5s)
    for (let i = 0; i < 40 && studioRev._reverseTimer; i++) {
      studioRev._reverseTimer.fn();
    }
    assert.equal(revVideo.currentTime, 2.5);
    assert.equal(studioRev.shuttleSpeed, 0);
    assert.equal(studioRev._reverseTimer, null);

    // 2. Forward 2x speed trimmed clip: trim_in = 12 (0.5s), trim_out = 60 (2.5s), speed = 2
    const spdState = model.parseState(JSON.stringify({
      version: 1,
      requires: ['clip-edits-1'],
      boxes: [{ id: 's1', frames: 72, exact: true, trim_in: 12, trim_out: 60, speed: 2, prompt: '2x trimmed' }],
    }));
    const spdVideo = document.createElement('video');
    spdVideo.dataset = { view: 'take', box: 's1', stacked: '0' };
    spdVideo.duration = 3.0;
    spdVideo.currentTime = 1.0;

    const studioSpd = {
      ...studioRev,
      shuttleSpeed: 0,
      _reverseTimer: null,
      host: { editor: { state: spdState } },
      activePlayer: () => ({ kind: 'video', video: spdVideo }),
    };

    // Press J once (-1x on 2x clip): steps -2/24s per tick, stops cleanly at trim_in (0.5s), never rewinds to 0s
    Studio.prototype.shuttle.call(studioSpd, -1);
    assert.ok(Math.abs(spdVideo.currentTime - (1.0 - 2 / 24)) < 1e-6);
    for (let i = 0; i < 20 && studioSpd._reverseTimer; i++) {
      studioSpd._reverseTimer.fn();
    }
    assert.equal(spdVideo.currentTime, 0.5);
    assert.equal(studioSpd.shuttleSpeed, 0);
    assert.equal(studioSpd._reverseTimer, null);
  } finally {
    globalThis.setInterval = realSetInterval;
    globalThis.clearInterval = realClearInterval;
  }
});
