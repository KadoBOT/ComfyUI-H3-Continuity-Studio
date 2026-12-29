// Synchronized split-wipe and side-by-side A/B stage comparison tests.
import test from 'node:test';
import assert from 'node:assert/strict';
import { installDom, buttonNamed } from './fake_dom.mjs';

installDom();

// Enhance fake DOM <video> nodes with media playback state and load/pause/play tracking.
const origCreateElement = document.createElement;
function makeMediaDom() {
  const createdVideos = [];
  document.createElement = (tag) => {
    const node = origCreateElement(tag);
    node.matches = (selector) => {
      if (selector === '.h3cx-message') return node.className === 'h3cx-message';
      if (selector === '.h3cx-live') return node.className === 'h3cx-live';
      if (selector === 'video:not(.h3cx-live)') return tag === 'video' && node.className !== 'h3cx-live';
      if (selector === `${tag}.h3cx-live`) return node.className === 'h3cx-live';
      return false;
    };
    node.querySelectorAll = (selector) => {
      const out = [];
      const walk = (parent) => {
        for (const child of parent.children ?? []) {
          if (child.matches?.(selector)) out.push(child);
          walk(child);
        }
      };
      walk(node);
      return out;
    };
    node.querySelector = (selector) => node.querySelectorAll(selector)[0] ?? null;
    if (tag === 'video') {
      node._paused = true;
      node._currentTime = 0;
      node._duration = 4.0;
      node._playbackRate = 1;
      node._muted = false;
      node._readyState = 4;
      node._pauseCalls = 0;
      node._loadCalls = 0;
      node._playCalls = 0;
      node._seekCalls = 0;
      Object.defineProperty(node, 'src', {
        get: () => node.getAttribute('src') ?? '',
        set: (v) => node.setAttribute('src', v),
      });
      Object.defineProperty(node, 'paused', { get: () => node._paused });
      Object.defineProperty(node, 'duration', {
        get: () => node._duration,
        set: (v) => { node._duration = v; },
      });
      Object.defineProperty(node, 'readyState', {
        get: () => node._readyState,
        set: (v) => { node._readyState = v; },
      });
      Object.defineProperty(node, 'currentTime', {
        get: () => node._currentTime,
        set: (v) => {
          node._seekCalls += 1;
          node._currentTime = Number(v) || 0;
        },
      });
      Object.defineProperty(node, 'playbackRate', {
        get: () => node._playbackRate,
        set: (v) => { node._playbackRate = Number(v) || 1; },
      });
      Object.defineProperty(node, 'muted', {
        get: () => node._muted,
        set: (v) => { node._muted = Boolean(v); },
      });
      node.play = () => {
        node._playCalls += 1;
        node._paused = false;
        node.dispatchEvent(new CustomEvent('play'));
        return Promise.resolve();
      };
      node.pause = () => {
        node._pauseCalls += 1;
        node._paused = true;
        node.dispatchEvent(new CustomEvent('pause'));
      };
      node.load = () => {
        node._loadCalls += 1;
      };
      createdVideos.push(node);
    }
    return node;
  };
  return {
    createdVideos,
    restore() { document.createElement = origCreateElement; },
  };
}

const { ComparePlayer, DRIFT_THRESHOLD_SEC, COMPARE_FPS, formatCompareTimecode } = await import('../../web/h3c_compare_player.mjs');
const { TakesPanel } = await import('../../web/h3c_takes.mjs');
const { Studio } = await import('../../web/h3c_studio.mjs');
const { idleWatch } = await import('../../web/h3c_render_watch.mjs');

const output = (filename) => ({ filename, subfolder: 'h3c', type: 'output' });
const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

test('TakesPanel renders Compare button on saved take rows and dispatches h3c-compare-take', async () => {
  const media = makeMediaDom();
  try {
    const take = (n, extra = {}) => ({
      folder: `takes/t${n}`, created: `2026-12-19T10:0${n}:00`, seed: 100 + n, usable: true,
      video: output(`t${n}.mp4`), ...extra,
    });
    const editor = {
      state: { boxes: [{ id: 'box-1' }] }, selected: 0, stale: false, activeTab: 'takes',
      status: { ok: true, boxes: [{ id: 'box-1', status: 'done', video: output('t0.mp4') }] },
      host: {
        projectAttached: false,
        takes: async () => ({
          ok: true,
          bridge: null,
          box: { in_use: take(0), takes: [take(1), take(2, { video: null })], warnings: [] },
        }),
      },
      box() { return this.state.boxes[this.selected]; },
      statusOf(box) { return this.status.boxes.find((item) => item.id === box?.id); },
    };
    const panel = new TakesPanel(editor);
    panel.render();
    await settle();

    const rows = panel.boxSection.rowsEl.children.filter((n) => n !== panel.boxSection.confirmEl);
    assert.equal(rows.length, 2);

    const compare1 = buttonNamed(rows[0], 'Compare');
    const compare2 = buttonNamed(rows[1], 'Compare');
    assert.equal(compare1.disabled, false);
    assert.equal(compare2.disabled, true, 'saved take without video disables Compare');

    let received = null;
    panel.root.addEventListener('h3c-compare-take', (ev) => { received = ev.detail; });
    compare1.click();

    assert.ok(received, 'clicking Compare dispatches h3c-compare-take');
    assert.equal(received.box, 'box-1');
    assert.equal(received.bridge, false);
    assert.equal(received.take, 'takes/t1');
    assert.equal(received.video.filename, 't1.mp4');
    assert.equal(received.inUseVideo.filename, 't0.mp4');
    assert.equal(received.usable, true);
  } finally {
    media.restore();
  }
});

test('ComparePlayer supports split-wipe and side-by-side layouts while preserving timestamp and playing state', () => {
  const media = makeMediaDom();
  try {
    const player = new ComparePlayer({
      srcA: '/view/active.mp4',
      srcB: '/view/saved.mp4',
      labelA: 'A · Active',
      labelB: 'B · Saved',
    });

    assert.equal(player.layout, 'wipe');
    assert.equal(player.root.dataset.layout, 'wipe');
    assert.equal(player.divider.hidden, false);
    assert.equal(player.wipeButton.getAttribute('aria-pressed'), 'true');
    assert.equal(player.sideBySideButton.getAttribute('aria-pressed'), 'false');

    const vidA = player.videoA;
    const vidB = player.videoB;
    player.seek(1.5);
    player.play();
    assert.equal(player.paused, false);
    assert.equal(vidA.currentTime, 1.5);
    assert.equal(vidB.currentTime, 1.5);

    // Switch to Side by Side: same <video> elements, timestamp & playing state preserved.
    player.sideBySideButton.click();
    assert.equal(player.layout, 'side-by-side');
    assert.equal(player.root.dataset.layout, 'side-by-side');
    assert.equal(player.divider.hidden, true);
    assert.equal(player.videoA, vidA);
    assert.equal(player.videoB, vidB);
    assert.equal(player.currentTime, 1.5);
    assert.equal(player.paused, false);

    // Switch back to Wipe: still playing at 1.5s.
    player.wipeButton.click();
    assert.equal(player.layout, 'wipe');
    assert.equal(player.divider.hidden, false);
    assert.equal(player.currentTime, 1.5);
    assert.equal(player.paused, false);

    player.destroy();
    player.root.remove();
  } finally {
    media.restore();
  }
});

test('ComparePlayer split-wipe divider is keyboard accessible and supports pointer drag', () => {
  const media = makeMediaDom();
  try {
    const player = new ComparePlayer({ srcA: '/view/a.mp4', srcB: '/view/b.mp4' });
    const div = player.divider;

    assert.equal(div.getAttribute('role'), 'slider');
    assert.equal(div.getAttribute('aria-valuemin'), '0');
    assert.equal(div.getAttribute('aria-valuemax'), '100');
    assert.equal(div.getAttribute('aria-valuenow'), '50');
    assert.equal(div.tabIndex, 0);

    // Keyboard Right Arrow increases wipe by 2% and stops propagation so Studio doesn't step frames.
    let prevented = false;
    let stopped = false;
    const keyEv = (key, shiftKey = false) => {
      prevented = false;
      stopped = false;
      const ev = new CustomEvent('keydown', { bubbles: true, cancelable: true });
      ev.key = key;
      ev.shiftKey = shiftKey;
      ev.preventDefault = () => { prevented = true; };
      ev.stopPropagation = () => { stopped = true; };
      div.dispatchEvent(ev);
    };

    keyEv('ArrowRight');
    assert.equal(player.wipe, 52);
    assert.equal(div.getAttribute('aria-valuenow'), '52');
    assert.equal(prevented, true);
    assert.equal(stopped, true);

    keyEv('ArrowLeft', true);
    assert.equal(player.wipe, 42);
    assert.equal(div.getAttribute('aria-valuenow'), '42');

    keyEv('Home');
    assert.equal(player.wipe, 0);
    assert.equal(div.getAttribute('aria-valuenow'), '0');

    keyEv('End');
    assert.equal(player.wipe, 100);
    assert.equal(div.getAttribute('aria-valuenow'), '100');

    // Pointer drag across a 400px-wide stage
    player.stage.getBoundingClientRect = () => ({ left: 100, width: 400, top: 0, height: 225 });
    const ptrEv = (type, clientX) => {
      const ev = new CustomEvent(type, { bubbles: true, cancelable: true });
      ev.button = 0;
      ev.pointerId = 1;
      ev.clientX = clientX;
      div.dispatchEvent(ev);
    };
    ptrEv('pointerdown', 200); // (200 - 100) / 400 = 25%
    assert.equal(player.wipe, 25);
    assert.equal(div.getAttribute('aria-valuenow'), '25');
    ptrEv('pointermove', 400); // (400 - 100) / 400 = 75%
    assert.equal(player.wipe, 75);
    assert.equal(div.getAttribute('aria-valuenow'), '75');
    ptrEv('pointerup', 400);
    assert.equal(div.classList.contains('is-dragging'), false);

    player.destroy();
  } finally {
    media.restore();
  }
});

test('ComparePlayer Swap A/B and audio selector enforce mutually exclusive audio', () => {
  const media = makeMediaDom();
  try {
    const player = new ComparePlayer({ srcA: '/view/a.mp4', srcB: '/view/b.mp4' });

    // Default: A unmuted, B muted
    assert.equal(player.audioSource, 'a');
    assert.equal(player.videoA.muted, false);
    assert.equal(player.videoB.muted, true);

    // Switch audio to B: A muted, B unmuted
    player.audioBButton.click();
    assert.equal(player.audioSource, 'b');
    assert.equal(player.videoA.muted, true);
    assert.equal(player.videoB.muted, false);

    // Mute: both muted
    player.audioMuteButton.click();
    assert.equal(player.audioSource, 'mute');
    assert.equal(player.videoA.muted, true);
    assert.equal(player.videoB.muted, true);

    // Swap A/B toggles left/right pane classes without recreating videos
    assert.equal(player.paneA.classList.contains('h3ccmp-pane-left'), true);
    assert.equal(player.paneB.classList.contains('h3ccmp-pane-right'), true);
    player.swapButton.click();
    assert.equal(player.swapped, true);
    assert.equal(player.paneA.classList.contains('h3ccmp-pane-right'), true);
    assert.equal(player.paneB.classList.contains('h3ccmp-pane-left'), true);
    assert.equal(player.swapButton.getAttribute('aria-pressed'), 'true');

    player.destroy();
  } finally {
    media.restore();
  }
});

test('ComparePlayer clamps Take B seeks to its duration and only drift-corrects above 60ms threshold', () => {
  const media = makeMediaDom();
  try {
    const player = new ComparePlayer({ srcA: '/view/a.mp4', srcB: '/view/b.mp4' });
    player.videoA.duration = 5.0;
    player.videoB.duration = 3.2;

    // Seek past Take B's duration clamps Take B to 3.2s while Take A goes to 4.5s.
    player.seek(4.5);
    assert.equal(player.videoA.currentTime, 4.5);
    assert.equal(player.videoB.currentTime, 3.2);

    // Within 60ms drift: syncFollower({ force: false }) does NOT seek videoB.
    player.videoA._currentTime = 2.0;
    player.videoB._currentTime = 2.0 + (DRIFT_THRESHOLD_SEC * 0.5);
    const seeksBefore = player.videoB._seekCalls;
    assert.equal(player.syncFollower({ force: false }), false);
    assert.equal(player.videoB._seekCalls, seeksBefore);

    // Above 60ms drift: syncFollower({ force: false }) corrects videoB to master time.
    player.videoB._currentTime = 2.0 + DRIFT_THRESHOLD_SEC + 0.03;
    assert.equal(player.syncFollower({ force: false }), true);
    assert.equal(player.videoB.currentTime, 2.0);

    player.destroy();
  } finally {
    media.restore();
  }
});

test('Studio compare view integrates activePlayer(), StageTransport, switchButton, Use Take B, and file-lock release', () => {
  const media = makeMediaDom();
  try {
    const studio = Object.create(Studio.prototype);
    for (const name of [
      'screen', 'badge', 'hint', 'fullButton', 'takeButton', 'switchButton',
      'fullLinks', 'takeLinks', 'takeOpen', 'takeDownload', 'pinButton',
      'pinMenu', 'pinNote', 'soundtrackNote', 'exportStatus', 'exportProgress', 'exportMessage',
    ]) {
      studio[name] = document.createElement('div');
    }
    studio.view = 'take';
    studio.chosen = null;
    studio.comparePlayer = null;
    studio.sequencePlayer = null;
    studio._compareLayout = 'wipe';
    studio._compareWipe = 50;
    studio._compareAudio = 'a';
    studio._compareSwapped = false;
    studio._compareReturnView = null;
    studio.refresh = () => studio.refreshPlayer(idleWatch());

    let askedUse = null;
    const savedTakeObj = {
      folder: 'takes/t1', created: '2026-12-19T10:01:00', seed: 101, usable: true,
      video: output('t1.mp4'),
    };
    const activeFile = output('active.mp4');
    const editor = {
      selected: 0,
      playheadFrame: 0,
      state: { boxes: [{ id: 'a', frames: 96, trim_in: 0, trim_out: 96 }] },
      status: { ok: true, boxes: [{ id: 'a', status: 'done', video: { file: activeFile } }] },
      fullLink: Object.assign(document.createElement('a'), { hidden: true }),
      cast: { pinTargets: () => [] },
      takes: {
        list: { box: 'a', found: { ok: true, box: { in_use: { video: activeFile }, takes: [savedTakeObj] } } },
        boxSection: { kind: 'box', confirm: null },
        askUse(section, take) { askedUse = { section, take }; },
      },
      box() { return this.state.boxes[this.selected]; },
      statusOf(box) { return this.status.boxes.find((b) => b.id === box?.id) ?? null; },
      setPlayhead(f) { this.playheadFrame = f; },
    };
    studio.host = {
      editor,
      runningBox: () => null,
      viewUrl: (file) => `/view/${file.filename}`,
    };

    // Start on chosen take view at 1.0s
    studio.chosen = {
      box: 'a', bridge: false, take: 'takes/t1', created: savedTakeObj.created,
      seed: 101, usable: true, video: savedTakeObj.video, inUseVideo: activeFile,
      label: 'Box 1 · take rendered 12-19 10:01 · seed 101', inUseLabel: 'A · Active',
    };
    studio.view = 'chosen';
    studio.refresh();
    assert.equal(studio.switchButton.hidden, false);
    assert.equal(studio.switchButton.textContent, 'Compare A/B');
    const singleVideo = studio.activeVideo();
    assert.ok(singleVideo);
    singleVideo.currentTime = 1.0;

    // Clicking switchTake() enters 'compare' preserving timestamp 1.0s
    studio.switchTake();
    assert.equal(studio.view, 'compare');
    assert.equal(studio.switchButton.textContent, 'Exit compare');
    assert.equal(studio.switchButton.getAttribute('aria-pressed'), 'true');
    assert.equal(studio.activeVideo(), null, 'activeVideo() is null in compare mode');

    const active = studio.activePlayer();
    assert.equal(active.kind, 'compare');
    const cmp = active.player;
    assert.equal(cmp.videoA.currentTime, 1.0);
    assert.equal(cmp.videoB.currentTime, 1.0);

    // StageTransport controls drive both videos in lockstep
    studio.stepFrames(2);
    assert.ok(Math.abs(cmp.videoA.currentTime - (1.0 + 2 / 24)) < 1e-6);
    assert.ok(Math.abs(cmp.videoB.currentTime - (1.0 + 2 / 24)) < 1e-6);

    studio.togglePlayback();
    assert.equal(cmp.paused, false);
    assert.equal(cmp.videoA.paused, false);
    assert.equal(cmp.videoB.paused, false);

    studio.togglePlayback();
    assert.equal(cmp.paused, true);
    assert.equal(cmp.videoA.paused, true);
    assert.equal(cmp.videoB.paused, true);

    // Timeline seek drives both videos in lockstep
    studio.seekTimeline(48); // 2.0s at 24fps
    assert.equal(cmp.videoA.currentTime, 2.0);
    assert.equal(cmp.videoB.currentTime, 2.0);

    // Use Take B delegates to existing TakesPanel.askUse flow
    cmp.useBButton.click();
    assert.ok(askedUse);
    assert.equal(askedUse.take, savedTakeObj);

    // Windows file-lock safety: _takeChangeAffectsPlayer returns true and letGo() releases BOTH videos
    const deleteDetail = { action: 'delete', scope: 'take', boxId: 'a', bridge: false, take: 'takes/t1' };
    assert.equal(studio._takeChangeAffectsPlayer(deleteDetail), true);
    const vidA = cmp.videoA;
    const vidB = cmp.videoB;
    const loadsA = vidA._loadCalls;
    const loadsB = vidB._loadCalls;
    studio.letGo();
    assert.equal(vidA.getAttribute('src'), null);
    assert.equal(vidB.getAttribute('src'), null);
    assert.ok(vidA._loadCalls > loadsA, 'videoA.load() called on release');
    assert.ok(vidB._loadCalls > loadsB, 'videoB.load() called on release');
    assert.equal(studio.comparePlayer, null);
    assert.equal(studio.screen.querySelectorAll('video:not(.h3cx-live)').length, 0, 'no orphaned videos in screen');

    // Re-enter compare and exit cleanly back to single-take view
    studio.moving = false;
    studio.setView('compare');
    assert.equal(studio.activePlayer().kind, 'compare');
    studio.comparePlayer.seek(0.5);
    studio.exitCompare();
    assert.equal(studio.view, 'chosen');
    assert.equal(studio.comparePlayer, null);
    assert.ok(studio.activeVideo(), 'single-take activeVideo() works cleanly after exiting compare');
    assert.equal(studio.activeVideo().currentTime, 0.5);
  } finally {
    media.restore();
  }
});

test('ComparePlayer renders embedded scrubber above controls and syncs pointer/keyboard seeks in Wipe and Side by Side', () => {
  const media = makeMediaDom();
  try {
    const timeChanges = [];
    const player = new ComparePlayer({
      srcA: '/view/a.mp4',
      srcB: '/view/b.mp4',
      onTimeChange: (t) => timeChanges.push(t),
    });

    // Scrubber bar is directly above .h3ccmp-controls
    assert.equal(player.root.children[0], player.stage);
    assert.equal(player.root.children[1], player.scrubberBar);
    assert.equal(player.root.children[2], player.controls);

    // Frame-stepped range input with accessible ARIA labels
    assert.equal(player.scrubber.type, 'range');
    assert.equal(player.scrubber.step, String(1 / COMPARE_FPS));
    assert.equal(player.scrubber.getAttribute('aria-label'), 'Seek comparison playback');
    assert.equal(player.scrubber.disabled, false);

    // Set durations (Take A 5.0s, Take B 3.0s) and fire loadedmetadata
    player.videoA.duration = 5.0;
    player.videoB.duration = 3.0;
    player.videoA.dispatchEvent(new CustomEvent('loadedmetadata'));
    assert.equal(player.scrubber.max, '5');
    assert.equal(player.timeCurrentEl.textContent, '00:00.00 · f0');
    assert.equal(player.timeDurationEl.textContent, '00:05.00 · f120');
    assert.equal(formatCompareTimecode(2.5), '00:02.12 · f60');

    // Dragging/inputting scrubber seeks videoA & videoB in sync, clamping videoB to its duration
    player.scrubber.value = '4.0';
    player.scrubber.dispatchEvent(new CustomEvent('input', { bubbles: true }));
    assert.equal(player.videoA.currentTime, 4.0);
    assert.equal(player.videoB.currentTime, 3.0);
    assert.equal(player.timeCurrentEl.textContent, '00:04.00 · f96');
    assert.equal(timeChanges.at(-1), 4.0);

    // Keyboard navigation on scrubber works in Wipe mode without moving split-wipe divider
    const dispatchKey = (target, key, shiftKey = false) => {
      let prevented = false;
      let stopped = false;
      const ev = new CustomEvent('keydown', { bubbles: true, cancelable: true });
      ev.key = key;
      ev.shiftKey = shiftKey;
      ev.preventDefault = () => { prevented = true; };
      ev.stopPropagation = () => { stopped = true; };
      target.dispatchEvent(ev);
      return { prevented, stopped };
    };

    const wipeBefore = player.wipe;
    player.seek(2.0);
    let res = dispatchKey(player.scrubber, 'ArrowRight');
    assert.equal(res.prevented, true);
    assert.equal(res.stopped, true);
    assert.ok(Math.abs(player.videoA.currentTime - (2.0 + 1 / 24)) < 1e-6);
    assert.ok(Math.abs(player.videoB.currentTime - (2.0 + 1 / 24)) < 1e-6);
    assert.equal(player.wipe, wipeBefore, 'scrubber keys do not move split-wipe divider');

    res = dispatchKey(player.scrubber, 'ArrowLeft');
    assert.ok(Math.abs(player.videoA.currentTime - 2.0) < 1e-6);

    res = dispatchKey(player.scrubber, 'ArrowRight', true); // Shift jump (+1s)
    assert.ok(Math.abs(player.videoA.currentTime - 3.0) < 1e-6);

    dispatchKey(player.scrubber, 'Home');
    assert.equal(player.videoA.currentTime, 0);
    assert.equal(player.timeCurrentEl.textContent, '00:00.00 · f0');

    dispatchKey(player.scrubber, 'End');
    assert.equal(player.videoA.currentTime, 5.0);
    assert.equal(player.videoB.currentTime, 3.0);
    assert.equal(player.timeCurrentEl.textContent, '00:05.00 · f120');

    // Keyboard scrubbing also works in Side by Side layout
    player.setLayout('side-by-side');
    assert.equal(player.layout, 'side-by-side');
    dispatchKey(player.scrubber, 'Home');
    assert.equal(player.videoA.currentTime, 0);
    dispatchKey(player.scrubber, 'ArrowRight', true);
    assert.ok(Math.abs(player.videoA.currentTime - 1.0) < 1e-6);
    assert.ok(Math.abs(player.videoB.currentTime - 1.0) < 1e-6);
    assert.equal(player.timeCurrentEl.textContent, '00:01.00 · f24');

    player.destroy();
  } finally {
    media.restore();
  }
});

test('Studio.useComparedTake lazily hydrates unloaded take list, handles deleted/incompatible takes, and respects guardrails', async () => {
  const media = makeMediaDom();
  try {
    const buildStudio = ({
      hydrateTakes = [],
      readOnly = [],
      projectAttached = false,
      stale = false,
      patchId = null,
    } = {}) => {
      const studio = Object.create(Studio.prototype);
      for (const name of [
        'screen', 'badge', 'hint', 'fullButton', 'takeButton', 'switchButton',
        'fullLinks', 'takeLinks', 'takeOpen', 'takeDownload', 'pinButton',
        'pinMenu', 'pinNote', 'soundtrackNote', 'exportStatus', 'exportProgress', 'exportMessage',
        'syncNoticeBanner', 'syncNoticeText',
      ]) {
        studio[name] = document.createElement('div');
      }
      studio.syncNoticeBanner.hidden = true;
      studio.view = 'compare';
      studio.comparePlayer = null;
      studio.sequencePlayer = null;
      studio._compareLayout = 'wipe';
      studio._compareWipe = 50;
      studio._compareAudio = 'a';
      studio._compareSwapped = false;
      studio.refresh = () => studio.refreshPlayer(idleWatch());

      const askedUse = [];
      let resolveAsk = null;
      let askCalls = 0;
      const activeFile = output('active.mp4');
      const takesPanel = {
        list: null, // Unloaded (simulates restored snapshot directly into compare mode)
        boxSection: { kind: 'box', confirm: null },
        patchSection: { kind: 'patch', confirm: null },
        ask(boxId) {
          askCalls += 1;
          return new Promise((resolve) => {
            resolveAsk = () => {
              this.list = {
                box: boxId,
                found: { ok: true, box: { in_use: { video: activeFile }, takes: hydrateTakes } },
              };
              resolve();
            };
          });
        },
        askPatch(boxId, pId) {
          askCalls += 1;
          return new Promise((resolve) => {
            resolveAsk = () => {
              this.list = {
                box: boxId,
                patch: pId,
                found: { ok: true, patch: { in_use: { video: activeFile }, takes: hydrateTakes } },
              };
              resolve();
            };
          });
        },
        askUse(section, take) { askedUse.push({ section, take }); },
      };

      const editor = {
        selected: 0,
        playheadFrame: 0,
        stale,
        readOnly,
        state: {
          boxes: [{
            id: 'a',
            frames: 96,
            trim_in: 0,
            trim_out: 96,
            ...(patchId ? { patches: [{ id: patchId }] } : {}),
          }],
        },
        status: { ok: true, boxes: [{ id: 'a', status: 'done', video: { file: activeFile } }] },
        fullLink: Object.assign(document.createElement('a'), { hidden: true }),
        cast: { pinTargets: () => [] },
        takes: takesPanel,
        host: { projectAttached },
        box() { return this.state.boxes[this.selected]; },
        statusOf(box) { return this.status.boxes.find((b) => b.id === box?.id) ?? null; },
        setPlayhead(f) { this.playheadFrame = f; },
      };
      studio.patchInspector = patchId ? { takesPanel } : null;
      studio.host = {
        editor,
        runningBox: () => null,
        viewUrl: (file) => `/view/${file.filename}`,
      };
      studio.chosen = {
        box: 'a',
        bridge: false,
        ...(patchId ? { patch: patchId } : {}),
        take: 'takes/t1',
        created: '2026-12-19T10:01:00',
        seed: 101,
        usable: true,
        video: output('t1.mp4'),
        inUseVideo: activeFile,
        label: 'Box 1 · take rendered 12-19 10:01 · seed 101',
        inUseLabel: 'A · Active',
      };
      studio.refresh();
      return {
        studio,
        editor,
        askedUse,
        getAskCalls: () => askCalls,
        finishAsk: () => resolveAsk?.(),
      };
    };

    // 1. Happy path: unloaded takes hydrate lazily with busy indicator, then promote via panel.askUse
    const savedTake = {
      folder: 'takes/t1', created: '2026-12-19T10:01:00', seed: 101, usable: true,
      video: output('t1.mp4'),
    };
    const okCase = buildStudio({ hydrateTakes: [savedTake] });
    const cmp1 = okCase.studio.comparePlayer;
    assert.equal(cmp1.useBButton.disabled, false);

    const promotePromise = okCase.studio.useComparedTake();
    assert.equal(okCase.getAskCalls(), 1);
    assert.equal(cmp1.useBButton.disabled, true, 'Use Take B disabled while loading takes');
    assert.equal(cmp1.useBButton.getAttribute('aria-busy'), 'true');
    assert.equal(cmp1.useBButton.textContent, 'Loading takes…');

    okCase.finishAsk();
    const promoted = await promotePromise;
    assert.equal(promoted, true);
    assert.equal(cmp1.useBButton.getAttribute('aria-busy'), 'false');
    assert.equal(cmp1.useBButton.textContent, 'Use Take B');
    assert.equal(okCase.askedUse.length, 1);
    assert.equal(okCase.askedUse[0].take, savedTake);

    // 2. Deleted take after hydration: Use Take B becomes disabled with tooltip + user-visible notice
    const deletedCase = buildStudio({ hydrateTakes: [] });
    const delPromise = deletedCase.studio.useComparedTake();
    deletedCase.finishAsk();
    const delResult = await delPromise;
    assert.equal(delResult, false);
    assert.equal(deletedCase.askedUse.length, 0);
    assert.equal(deletedCase.studio.comparePlayer.useBButton.disabled, true);
    assert.match(deletedCase.studio.comparePlayer.useBButton.title, /no longer available/i);
    assert.equal(deletedCase.studio.syncNoticeBanner.hidden, false);
    assert.match(deletedCase.studio.syncNoticeText.textContent, /no longer available/i);

    // 3. Incompatible take after hydration: Use Take B disabled with reason tooltip + notice
    const badTake = {
      folder: 'takes/t1', created: '2026-12-19T10:01:00', seed: 101, usable: false,
      why: 'different frame count', video: output('t1.mp4'),
    };
    const badCase = buildStudio({ hydrateTakes: [badTake] });
    const badPromise = badCase.studio.useComparedTake();
    badCase.finishAsk();
    const badResult = await badPromise;
    assert.equal(badResult, false);
    assert.equal(badCase.askedUse.length, 0);
    assert.equal(badCase.studio.comparePlayer.useBButton.disabled, true);
    assert.match(badCase.studio.comparePlayer.useBButton.title, /different frame count/i);
    assert.equal(badCase.studio.syncNoticeBanner.hidden, false);
    assert.match(badCase.studio.syncNoticeText.textContent, /different frame count/i);

    // 4. Patch take hydration uses askPatch
    const patchCase = buildStudio({ hydrateTakes: [savedTake], patchId: 'p-1' });
    const patchPromise = patchCase.studio.useComparedTake();
    assert.equal(patchCase.getAskCalls(), 1);
    patchCase.finishAsk();
    assert.equal(await patchPromise, true);
    assert.equal(patchCase.askedUse.length, 1);

    // 5. Guardrails: read-only, attached project, and stale status block hydration/promotion
    for (const opts of [
      { readOnly: ['unknown-feature'] },
      { projectAttached: true },
      { stale: true },
    ]) {
      const blocked = buildStudio({ hydrateTakes: [savedTake], ...opts });
      assert.equal(blocked.studio.comparePlayer.useBButton.disabled, true);
      assert.equal(await blocked.studio.useComparedTake(), false);
      assert.equal(blocked.getAskCalls(), 0);
      assert.equal(blocked.askedUse.length, 0);
    }
  } finally {
    media.restore();
  }
});

test('Studio preserves active forward L-shuttle playbackRate across refresh() in compare mode and resets on pause/K', () => {
  const media = makeMediaDom();
  try {
    const studio = Object.create(Studio.prototype);
    for (const name of [
      'screen', 'badge', 'hint', 'fullButton', 'takeButton', 'switchButton',
      'fullLinks', 'takeLinks', 'takeOpen', 'takeDownload', 'pinButton',
      'pinMenu', 'pinNote', 'soundtrackNote', 'exportStatus', 'exportProgress', 'exportMessage',
    ]) {
      studio[name] = document.createElement('div');
    }
    studio.view = 'compare';
    studio.comparePlayer = null;
    studio.sequencePlayer = null;
    studio.playbackRate = 1;
    studio.shuttleSpeed = 0;
    studio._compareLayout = 'wipe';
    studio._compareWipe = 50;
    studio._compareAudio = 'a';
    studio._compareSwapped = false;
    studio.refresh = () => studio.refreshPlayer(idleWatch());

    const activeFile = output('active.mp4');
    const savedFile = output('t1.mp4');
    const editor = {
      selected: 0,
      playheadFrame: 0,
      state: { boxes: [{ id: 'a', frames: 120, trim_in: 0, trim_out: 120 }] },
      status: { ok: true, boxes: [{ id: 'a', status: 'done', video: { file: activeFile } }] },
      fullLink: Object.assign(document.createElement('a'), { hidden: true }),
      cast: { pinTargets: () => [] },
      takes: { list: null },
      box() { return this.state.boxes[this.selected]; },
      statusOf(box) { return this.status.boxes.find((b) => b.id === box?.id) ?? null; },
      setPlayhead(f) { this.playheadFrame = f; },
    };
    studio.host = {
      editor,
      runningBox: () => null,
      viewUrl: (file) => `/view/${file.filename}`,
    };
    studio.chosen = {
      box: 'a', bridge: false, take: 'takes/t1', created: '2026-12-19T10:01:00',
      seed: 101, usable: true, video: savedFile, inUseVideo: activeFile,
      label: 'Box 1 · take 1', inUseLabel: 'A · Active',
    };

    // Initial mount applies base playback rate (1x)
    studio.refresh();
    const cmp = studio.comparePlayer;
    assert.ok(cmp);
    assert.equal(cmp.playbackRate, 1);

    // Press L twice -> 2x shuttle
    studio.shuttle(1);
    studio.shuttle(1);
    assert.equal(studio.shuttleSpeed, 2);
    assert.equal(cmp.playbackRate, 2);
    assert.equal(cmp.videoA.playbackRate, 2);
    assert.equal(cmp.videoB.playbackRate, 2);
    assert.equal(cmp.paused, false);

    // Background Studio refresh preserves 2x shuttle speed and playbackRate
    studio.refresh();
    assert.equal(studio.shuttleSpeed, 2);
    assert.equal(cmp.playbackRate, 2);
    assert.equal(cmp.videoA.playbackRate, 2);
    assert.equal(cmp.videoB.playbackRate, 2);

    // Press L again -> 4x shuttle, also preserved across refresh
    studio.shuttle(1);
    assert.equal(studio.shuttleSpeed, 4);
    assert.equal(cmp.playbackRate, 4);
    studio.refresh();
    assert.equal(studio.shuttleSpeed, 4);
    assert.equal(cmp.playbackRate, 4);

    // Pressing K (shuttle(0)) pauses and resets both shuttleSpeed and playbackRate to base rate
    studio.shuttle(0);
    assert.equal(cmp.paused, true);
    assert.equal(studio.shuttleSpeed, 0);
    assert.equal(cmp.playbackRate, 1);
    assert.equal(cmp.videoA.playbackRate, 1);
    assert.equal(cmp.videoB.playbackRate, 1);

    // Direct pause() during 2x shuttle with 0.75x base rate resets to 0.75x
    studio.setPlaybackRate(0.75);
    studio.shuttle(1);
    studio.shuttle(1);
    assert.equal(studio.shuttleSpeed, 2);
    assert.equal(cmp.playbackRate, 2);
    cmp.pause();
    assert.equal(cmp.paused, true);
    assert.equal(studio.shuttleSpeed, 0);
    assert.equal(cmp.playbackRate, 0.75);
    assert.equal(cmp.videoA.playbackRate, 0.75);
    assert.equal(cmp.videoB.playbackRate, 0.75);

    // Scrubber input updates Studio timeline playhead in sync
    cmp.videoA.duration = 5.0;
    cmp.videoB.duration = 5.0;
    cmp.videoA.dispatchEvent(new CustomEvent('loadedmetadata'));
    cmp.scrubber.value = '2.5';
    cmp.scrubber.dispatchEvent(new CustomEvent('input', { bubbles: true }));
    assert.equal(editor.playheadFrame, 60);
  } finally {
    media.restore();
  }
});
