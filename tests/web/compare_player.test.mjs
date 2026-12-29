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

const { ComparePlayer, DRIFT_THRESHOLD_SEC } = await import('../../web/h3c_compare_player.mjs');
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

test('ComparePlayer supports single-pointer stage click positioning and suppresses drag-release click', () => {
  const media = makeMediaDom();
  try {
    const wipeChanges = [];
    const player = new ComparePlayer({
      srcA: '/view/a.mp4',
      srcB: '/view/b.mp4',
      onWipeChange: (pct) => wipeChanges.push(pct),
    });
    player.stage.getBoundingClientRect = () => ({ left: 100, width: 400, top: 0, height: 225 });

    const stageClick = (clientX, { target = player.stage, button = 0 } = {}) => {
      const ev = new CustomEvent('click', { bubbles: true, cancelable: true });
      ev.button = button;
      ev.clientX = clientX;
      Object.defineProperty(ev, 'target', { value: target });
      player.stage.dispatchEvent(ev);
    };

    // Single-pointer stage click in wipe layout repositions divider
    stageClick(220); // (220 - 100) / 400 = 30%
    assert.equal(player.wipe, 30);
    assert.equal(player.divider.getAttribute('aria-valuenow'), '30');
    assert.equal(player.divider.getAttribute('aria-valuetext'), '30%');
    assert.deepEqual(wipeChanges, [30]);

    // Click targeting divider or its handle is ignored
    stageClick(380, { target: player.divider });
    stageClick(380, { target: player.handle });
    assert.equal(player.wipe, 30);

    // Non-finite clientX and zero-width stage are ignored
    stageClick(Number.NaN);
    stageClick(undefined);
    assert.equal(player.wipe, 30);
    player.stage.getBoundingClientRect = () => ({ left: 100, width: 0, top: 0, height: 225 });
    stageClick(380);
    assert.equal(player.wipe, 30);
    player.stage.getBoundingClientRect = () => ({ left: 100, width: 400, top: 0, height: 225 });

    // Side-by-side layout ignores stage clicks
    player.setLayout('side-by-side');
    stageClick(380);
    assert.equal(player.wipe, 30);
    player.setLayout('wipe');

    // Drag release suppresses the immediate stage click, but subsequent stage clicks work
    const ptrEv = (type, clientX) => {
      const ev = new CustomEvent(type, { bubbles: true, cancelable: true });
      ev.button = 0;
      ev.pointerId = 1;
      ev.clientX = clientX;
      player.divider.dispatchEvent(ev);
    };
    ptrEv('pointerdown', 300); // 50%
    ptrEv('pointermove', 340); // 60%
    ptrEv('pointerup', 340);
    assert.equal(player.wipe, 60);

    stageClick(140); // immediately after drag release -> suppressed
    assert.equal(player.wipe, 60);

    stageClick(140); // subsequent normal click -> 10%
    assert.equal(player.wipe, 10);

    // pointercancel does NOT suppress the next stage click
    ptrEv('pointerdown', 300); // 50%
    ptrEv('pointercancel', 300);
    stageClick(180); // (180 - 100) / 400 = 20%
    assert.equal(player.wipe, 20);

    // destroy() removes the stage click listener
    const callsBeforeDestroy = wipeChanges.length;
    player.destroy();
    stageClick(420);
    assert.equal(player.wipe, 20);
    assert.equal(wipeChanges.length, callsBeforeDestroy);
  } finally {
    media.restore();
  }
});

test('ComparePlayer provides single-pointer wipe step and preset toolbar controls', () => {
  const media = makeMediaDom();
  try {
    const wipeChanges = [];
    const player = new ComparePlayer({
      srcA: '/view/a.mp4',
      srcB: '/view/b.mp4',
      onWipeChange: (pct) => wipeChanges.push(pct),
    });

    assert.equal(player.wipeGroup.getAttribute('role'), 'group');
    assert.equal(player.wipeGroup.getAttribute('aria-label'), 'Split wipe position');
    assert.equal(player.wipeGroup.hidden, false);

    const stepLeft = buttonNamed(player.controls, '-5%');
    const preset25 = buttonNamed(player.controls, '25%');
    const preset50 = buttonNamed(player.controls, '50%');
    const preset75 = buttonNamed(player.controls, '75%');
    const stepRight = buttonNamed(player.controls, '+5%');

    assert.equal(stepLeft.getAttribute('aria-label'), 'Move split wipe left 5%');
    assert.equal(preset25.getAttribute('aria-label'), 'Set split wipe to 25%');
    assert.equal(preset50.getAttribute('aria-label'), 'Set split wipe to 50%');
    assert.equal(preset75.getAttribute('aria-label'), 'Set split wipe to 75%');
    assert.equal(stepRight.getAttribute('aria-label'), 'Move split wipe right 5%');

    // Initial state at 50%: 50% pressed, step buttons enabled
    assert.equal(preset25.getAttribute('aria-pressed'), 'false');
    assert.equal(preset50.getAttribute('aria-pressed'), 'true');
    assert.equal(preset75.getAttribute('aria-pressed'), 'false');
    assert.equal(stepLeft.disabled, false);
    assert.equal(stepRight.disabled, false);

    // Preset clicks update wipe and aria-pressed
    preset25.click();
    assert.equal(player.wipe, 25);
    assert.equal(preset25.getAttribute('aria-pressed'), 'true');
    assert.equal(preset50.getAttribute('aria-pressed'), 'false');
    assert.equal(preset75.getAttribute('aria-pressed'), 'false');

    preset75.click();
    assert.equal(player.wipe, 75);
    assert.equal(preset25.getAttribute('aria-pressed'), 'false');
    assert.equal(preset75.getAttribute('aria-pressed'), 'true');

    // Step buttons move by 5% and clear preset aria-pressed
    stepRight.click();
    assert.equal(player.wipe, 80);
    assert.equal(preset75.getAttribute('aria-pressed'), 'false');

    stepLeft.click();
    assert.equal(player.wipe, 75);
    assert.equal(preset75.getAttribute('aria-pressed'), 'true');

    // Preset aria-pressed matches 1-decimal rendered value (< 0.05 tolerance), not integer rounding
    player.setWipe(50.4);
    assert.equal(preset50.getAttribute('aria-pressed'), 'false');
    player.setWipe(49.98);
    assert.equal(preset50.getAttribute('aria-pressed'), 'true');
    player.setWipe(50);

    // Boundary disabled states at 0% and 100%
    player.setWipe(0);
    assert.equal(stepLeft.disabled, true);
    assert.equal(stepRight.disabled, false);
    stepRight.click();
    assert.equal(player.wipe, 5);
    assert.equal(stepLeft.disabled, false);

    player.setWipe(100);
    assert.equal(stepLeft.disabled, false);
    assert.equal(stepRight.disabled, true);
    stepLeft.click();
    assert.equal(player.wipe, 95);
    assert.equal(stepRight.disabled, false);

    assert.ok(wipeChanges.includes(25));
    assert.ok(wipeChanges.includes(75));
    assert.ok(wipeChanges.includes(80));

    // Layout toggle hides wipeGroup in side-by-side and restores it in wipe
    player.sideBySideButton.click();
    assert.equal(player.wipeGroup.hidden, true);
    player.wipeButton.click();
    assert.equal(player.wipeGroup.hidden, false);

    player.destroy();
  } finally {
    media.restore();
  }
});

test('ComparePlayer preserves keyboard focus when step buttons disable at 0% and 100%', () => {
  const media = makeMediaDom();
  const prevActive = document.activeElement;
  try {
    const player = new ComparePlayer({ srcA: '/view/a.mp4', srcB: '/view/b.mp4', wipe: 5 });
    const stepLeft = player.wipeStepLeftButton;
    const stepRight = player.wipeStepRightButton;

    // Simulate browser focus + disabling a focused element dropping activeElement to null.
    const wireBrowserFocus = (node) => {
      let isDisabled = Boolean(node.disabled);
      Object.defineProperty(node, 'disabled', {
        get: () => isDisabled,
        set: (v) => {
          isDisabled = Boolean(v);
          if (isDisabled && document.activeElement === node) document.activeElement = null;
        },
        configurable: true,
      });
      node.focus = () => {
        if (!node.disabled) document.activeElement = node;
      };
    };
    wireBrowserFocus(stepLeft);
    wireBrowserFocus(stepRight);
    wireBrowserFocus(player.divider);

    // Focusing -5% at 5% and activating it moves wipe to 0%, disables -5%, and moves focus to +5%.
    stepLeft.focus();
    assert.equal(document.activeElement, stepLeft);
    stepLeft.click();
    assert.equal(player.wipe, 0);
    assert.equal(stepLeft.disabled, true);
    assert.equal(stepRight.disabled, false);
    assert.equal(document.activeElement, stepRight, 'focus moves to +5% before -5% is disabled');

    // Focusing +5% at 95% and activating it moves wipe to 100%, disables +5%, and moves focus to -5%.
    player.setWipe(95);
    stepRight.focus();
    assert.equal(document.activeElement, stepRight);
    stepRight.click();
    assert.equal(player.wipe, 100);
    assert.equal(stepRight.disabled, true);
    assert.equal(stepLeft.disabled, false);
    assert.equal(document.activeElement, stepLeft, 'focus moves to -5% before +5% is disabled');

    player.destroy();
  } finally {
    document.activeElement = prevActive;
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
