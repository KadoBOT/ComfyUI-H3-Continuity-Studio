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

const {
  ComparePlayer,
  DRIFT_THRESHOLD_SEC,
  COMPARE_FPS,
  DEFAULT_LEAD_IN_SEC,
  formatCompareTimecode,
  resolveSectionCandidates,
  canCompareTakes,
  pickDefaultPair,
  resolvePrecedingLeadIn,
} = await import('../../web/h3c_compare_player.mjs');
const { TakesPanel } = await import('../../web/h3c_takes.mjs');
const { Studio, isEditableTarget, isPlaybackScrubber, shouldNativeSpacePassThrough } = await import('../../web/h3c_studio.mjs');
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

test('Compare scrubber range input keeps Space and J/K/L shortcuts active while focused', () => {
  const media = makeMediaDom();
  const prevActive = Object.getOwnPropertyDescriptor(document, 'activeElement');
  try {
    const rangeInput = document.createElement('input');
    rangeInput.type = 'range';
    const textInput = document.createElement('input');
    textInput.type = 'text';
    const checkboxInput = document.createElement('input');
    checkboxInput.type = 'checkbox';
    const textarea = document.createElement('textarea');

    assert.equal(isEditableTarget(rangeInput), true);
    assert.equal(shouldNativeSpacePassThrough(rangeInput), true);
    assert.equal(isEditableTarget(textInput), true);
    assert.equal(shouldNativeSpacePassThrough(textInput), true);
    assert.equal(isEditableTarget(checkboxInput), true);
    assert.equal(shouldNativeSpacePassThrough(checkboxInput), true);
    assert.equal(isEditableTarget(textarea), true);

    const studio = Object.create(Studio.prototype);
    studio.root = document.createElement('div');
    studio.screen = document.createElement('div');
    studio.root.append(studio.screen);
    studio.view = 'compare';
    studio.focusPage = false;
    studio.playbackRate = 1;
    studio.shuttleSpeed = 0;
    studio.syncTransport = () => {};
    studio.syncPlayhead = () => {};

    const cmp = new ComparePlayer({
      srcA: '/a.mp4',
      srcB: '/b.mp4',
      onTimeChange: () => {},
      onStateChange: () => {},
    });
    cmp.videoA.duration = 5.0;
    cmp.videoB.duration = 5.0;
    cmp.videoA.dispatchEvent(new CustomEvent('loadedmetadata'));
    studio.comparePlayer = cmp;
    studio.screen.append(cmp.root);

    Object.defineProperty(document, 'activeElement', { configurable: true, get: () => cmp.scrubber });

    const fireKey = (key, extra = {}) => {
      let prevented = false;
      let stopped = false;
      const ev = {
        key,
        code: key === ' ' ? 'Space' : `Key${String(key).toUpperCase()}`,
        target: cmp.scrubber,
        ctrlKey: false,
        metaKey: false,
        altKey: false,
        shiftKey: false,
        repeat: false,
        isComposing: false,
        defaultPrevented: false,
        preventDefault() { prevented = true; this.defaultPrevented = true; },
        stopPropagation() { stopped = true; },
        ...extra,
      };
      studio.key(ev);
      return { prevented, stopped };
    };

    // Space toggles playback while scrubber is focused
    assert.equal(cmp.paused, true);
    const spaceRes = fireKey(' ');
    assert.equal(spaceRes.prevented, true);
    assert.equal(cmp.paused, false);
    fireKey(' ');
    assert.equal(cmp.paused, true);

    // L starts forward shuttle (1x -> 2x), K stops, J starts reverse shuttle
    fireKey('l');
    assert.equal(studio.shuttleSpeed, 1);
    assert.equal(cmp.paused, false);
    fireKey('l');
    assert.equal(studio.shuttleSpeed, 2);
    assert.equal(cmp.playbackRate, 2);
    fireKey('k');
    assert.equal(studio.shuttleSpeed, 0);
    assert.equal(cmp.paused, true);
    cmp.seek(2.0);
    fireKey('j');
    assert.equal(studio.shuttleSpeed, -1);
    studio._stopReverseShuttle?.();

    // ArrowRight on scrubber is handled by scrubber keydown with stopPropagation()
    cmp.seek(1.0);
    let arrowStopped = false;
    const arrowEv = new CustomEvent('keydown', { bubbles: true, cancelable: true });
    arrowEv.key = 'ArrowRight';
    arrowEv.stopPropagation = () => { arrowStopped = true; };
    cmp.scrubber.dispatchEvent(arrowEv);
    assert.equal(arrowStopped, true);
    assert.ok(Math.abs(cmp.currentTime - (1.0 + 1 / COMPARE_FPS)) < 1e-6);

    cmp.destroy();
  } finally {
    if (prevActive) Object.defineProperty(document, 'activeElement', prevActive);
    else delete document.activeElement;
    media.restore();
  }
});

test('ComparePlayer suppresses RAF/timeupdate scrubber overwrites during pointer drag and avoids duplicate seek on change', () => {
  const media = makeMediaDom();
  const prevRaf = globalThis.requestAnimationFrame;
  const prevCancelRaf = globalThis.cancelAnimationFrame;
  const prevWindow = globalThis.window;
  let rafCallback = null;
  const winListeners = new Map();
  const fakeWindow = {
    addEventListener(type, fn) {
      if (!winListeners.has(type)) winListeners.set(type, new Set());
      winListeners.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      winListeners.get(type)?.delete(fn);
    },
    dispatchEvent(ev) {
      for (const fn of [...(winListeners.get(ev.type) ?? [])]) fn(ev);
    },
  };
  globalThis.window = fakeWindow;
  globalThis.requestAnimationFrame = (cb) => { rafCallback = cb; return 1; };
  globalThis.cancelAnimationFrame = () => { rafCallback = null; };
  try {
    const player = new ComparePlayer({ srcA: '/a.mp4', srcB: '/b.mp4' });
    player.root.isConnected = true;
    player.videoA.duration = 5.0;
    player.videoB.duration = 5.0;
    player.videoA.dispatchEvent(new CustomEvent('loadedmetadata'));
    player.play();

    // Begin pointer drag on scrubber
    const down = new CustomEvent('pointerdown', { bubbles: true });
    down.button = 0;
    down.pointerId = 7;
    player.scrubber.dispatchEvent(down);
    player.scrubber.value = '2.5';

    // Active playback timeupdate and RAF tick must NOT overwrite scrubber.value while dragging
    player.videoA._currentTime = 1.0;
    player.videoA.dispatchEvent(new CustomEvent('timeupdate'));
    assert.equal(player.scrubber.value, '2.5');
    if (rafCallback) rafCallback();
    assert.equal(player.scrubber.value, '2.5');

    // Input seeks once, and subsequent pointerup + change with same value does not trigger a duplicate seek
    const seeksBefore = player.videoA._seekCalls;
    player.scrubber.dispatchEvent(new CustomEvent('input', { bubbles: true }));
    assert.equal(player.videoA._seekCalls, seeksBefore + 1);
    assert.equal(player.videoA.currentTime, 2.5);

    const up = new CustomEvent('pointerup');
    up.pointerId = 7;
    fakeWindow.dispatchEvent(up);
    player.scrubber.dispatchEvent(new CustomEvent('change', { bubbles: true }));
    assert.equal(player.videoA._seekCalls, seeksBefore + 1);

    // After pointerup, normal timeupdate resumes updating scrubber.value
    player.videoA._currentTime = 3.25;
    player.videoA.dispatchEvent(new CustomEvent('timeupdate'));
    assert.equal(player.scrubber.value, '3.25');

    // pointercancel also clears scrubbing, and destroy() cleans up window listeners
    player.scrubber.dispatchEvent(down);
    const cancel = new CustomEvent('pointercancel');
    cancel.pointerId = 7;
    fakeWindow.dispatchEvent(cancel);
    player.videoA._currentTime = 3.5;
    player.videoA.dispatchEvent(new CustomEvent('timeupdate'));
    assert.equal(player.scrubber.value, '3.5');

    assert.ok((winListeners.get('pointerup')?.size ?? 0) > 0);
    player.destroy();
    assert.equal(winListeners.get('pointerup')?.size ?? 0, 0);
    assert.equal(winListeners.get('pointercancel')?.size ?? 0, 0);
  } finally {
    globalThis.requestAnimationFrame = prevRaf;
    globalThis.cancelAnimationFrame = prevCancelRaf;
    globalThis.window = prevWindow;
    media.restore();
  }
});

test('Studio lazy hydration shields TakesPanel.ask() from background render() aborts and checks patch box match', async () => {
  const media = makeMediaDom();
  try {
    const savedTake = {
      folder: 'takes/t1', created: '2026-12-19T10:01:00', seed: 101, usable: true, video: output('t1.mp4'),
    };
    let resolveList;
    let lastSignal = null;
    const askedUse = [];
    const editor = {
      activeTab: 'clip', // Not on takes/box tab — background render() normally aborts listAbort
      readOnly: [],
      stale: false,
      status: { ok: true, boxes: [{ id: 'a', status: 'done', video: { file: output('active.mp4') } }], bridges: [] },
      state: { boxes: [{ id: 'a', frames: 120 }] },
      box() { return this.state.boxes[0]; },
      statusOf(b) { return this.status.boxes.find((x) => x.id === b?.id) ?? null; },
      bridgeStatusOf() { return null; },
      syncTakesEmpty() {},
      host: {
        projectAttached: false,
        takes(action, body, opts) {
          if (action === 'list') {
            lastSignal = opts?.signal ?? null;
            return new Promise((resolve) => {
              resolveList = () => resolve({ ok: true, box: { takes: [savedTake] }, bridge: { takes: [] } });
            });
          }
          return Promise.resolve({ ok: true });
        },
        viewUrl: (f) => `/view/${f.filename}`,
      },
    };
    const panel = new TakesPanel(editor);
    panel.askUse = (section, take) => { askedUse.push({ kind: section.kind, folder: take.folder }); };
    editor.takes = panel;

    const studio = Object.create(Studio.prototype);
    studio.host = { editor };
    studio.view = 'compare';
    studio.syncNoticeBanner = document.createElement('div');
    studio.syncNoticeBanner.hidden = true;
    studio.syncNoticeText = document.createElement('span');
    studio.showSyncNotice = (msg) => { studio.syncNoticeBanner.hidden = false; studio.syncNoticeText.textContent = msg; };
    studio.chosen = {
      box: 'a', bridge: false, take: 'takes/t1', created: '2026-12-19T10:01:00',
      seed: 101, usable: true, video: savedTake.video, inUseVideo: output('active.mp4'),
    };
    studio.comparePlayer = new ComparePlayer({
      srcA: '/view/active.mp4', srcB: '/view/t1.mp4', canUseB: true,
    });

    const p = studio.useComparedTake();
    assert.ok(lastSignal, 'ask() should pass an AbortSignal');
    assert.equal(lastSignal.aborted, false);

    // Background status poll triggers takes.render() while on the Clip tab
    panel.render();
    assert.equal(lastSignal.aborted, false, 'shielded hydration must not be aborted by background render()');

    resolveList();
    assert.equal(await p, true);
    assert.equal(askedUse.length, 1);
    assert.equal(askedUse[0].folder, 'takes/t1');

    // Patch hydration checks BOTH list.box === chosen.box && list.patch === chosen.patch
    const patchStudio = Object.create(Studio.prototype);
    patchStudio.host = { editor };
    patchStudio.view = 'compare';
    patchStudio.syncNoticeBanner = document.createElement('div');
    patchStudio.syncNoticeBanner.hidden = true;
    patchStudio.syncNoticeText = document.createElement('span');
    patchStudio.showSyncNotice = (msg) => { patchStudio.syncNoticeBanner.hidden = false; patchStudio.syncNoticeText.textContent = msg; };
    patchStudio.patchInspector = {
      takesPanel: {
        list: { box: 'other-box', patch: 'p-1', found: { ok: true, takes: [] } },
        patchSection: { kind: 'patch', confirm: false },
        async askPatch() { /* leaves list pointing at other-box */ },
      },
    };
    patchStudio.chosen = {
      box: 'a', patch: 'p-1', bridge: false, take: 'takes/t1', usable: true,
      video: savedTake.video, inUseVideo: output('active.mp4'),
    };
    patchStudio.comparePlayer = new ComparePlayer({ srcA: '/a.mp4', srcB: '/b.mp4', canUseB: true });
    assert.equal(await patchStudio.useComparedTake(), false);
    assert.equal(patchStudio.chosen.usable, true, 'mismatched box must not falsely mark Take B deleted');
    assert.match(patchStudio.syncNoticeText.textContent, /still updating/i);
  } finally {
    media.restore();
  }
});

test('ComparePlayer sets/restores defaultPlaybackRate, preserves 1x L-shuttle at non-1x base rate, and clears stale shuttleSpeed on fresh mount', () => {
  const media = makeMediaDom();
  try {
    // 1. ComparePlayer sets defaultPlaybackRate and restores rate in onMetaA/onMetaB
    const player = new ComparePlayer({ srcA: '/a.mp4', srcB: '/b.mp4' });
    player.playbackRate = 2;
    assert.equal(player.videoA.defaultPlaybackRate, 2);
    assert.equal(player.videoB.defaultPlaybackRate, 2);
    // Simulate browser resetting playbackRate to 1 when metadata loads
    player.videoA._playbackRate = 1;
    player.videoB._playbackRate = 1;
    player.videoA.dispatchEvent(new CustomEvent('loadedmetadata'));
    player.videoB.dispatchEvent(new CustomEvent('loadedmetadata'));
    assert.equal(player.videoA.playbackRate, 2);
    assert.equal(player.videoA.defaultPlaybackRate, 2);
    assert.equal(player.videoB.playbackRate, 2);
    assert.equal(player.videoB.defaultPlaybackRate, 2);
    player.destroy();

    // 2. 1x L-shuttle with 0.5x base rate is preserved across refresh(), and mountedFresh clears stale shuttleSpeed
    const studio = Object.create(Studio.prototype);
    for (const name of [
      'screen', 'badge', 'hint', 'fullButton', 'takeButton', 'switchButton',
      'fullLinks', 'takeLinks', 'takeOpen', 'takeDownload', 'pinButton',
      'pinMenu', 'pinNote', 'soundtrackNote', 'exportStatus', 'exportProgress', 'exportMessage',
    ]) {
      studio[name] = document.createElement('div');
    }
    let transportSyncs = 0;
    studio.syncTransport = () => { transportSyncs += 1; };
    studio.view = 'compare';
    studio.comparePlayer = null;
    studio.sequencePlayer = null;
    studio.playbackRate = 0.5;
    studio.shuttleSpeed = 2; // Stale shuttle speed before fresh mount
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

    // Fresh mount clears stale shuttleSpeed=2 and applies base rate 0.5x
    studio.refresh();
    const cmp = studio.comparePlayer;
    assert.equal(studio.shuttleSpeed, 0);
    assert.equal(cmp.playbackRate, 0.5);
    assert.ok(transportSyncs > 0);

    // Single L press -> 1x shuttle while base rate is 0.5x
    studio.shuttle(1);
    assert.equal(studio.shuttleSpeed, 1);
    assert.equal(cmp.playbackRate, 1);
    assert.equal(cmp.paused, false);

    // Background refresh must preserve 1x L-shuttle instead of clobbering back to 0.5x
    studio.refresh();
    assert.equal(studio.shuttleSpeed, 1);
    assert.equal(cmp.playbackRate, 1);
  } finally {
    media.restore();
  }
});

test('Switching compared Take B or calling exitCompare mid-hydration clears busy state cleanly', async () => {
  const media = makeMediaDom();
  try {
    const take1 = { folder: 'takes/t1', created: '2026-12-19T10:01:00', seed: 101, usable: true, video: output('t1.mp4') };
    const take2 = { folder: 'takes/t2', created: '2026-12-19T10:02:00', seed: 102, usable: true, video: output('t2.mp4') };
    const resolvers = [];
    const askedUse = [];
    const panel = {
      list: null,
      boxSection: { kind: 'box', confirm: false },
      bridgeSection: { kind: 'bridge', confirm: false },
      ask() {
        return new Promise((resolve) => {
          resolvers.push(() => {
            panel.list = { box: 'a', found: { ok: true, box: { takes: [take1, take2] }, bridge: { takes: [] } } };
            resolve();
          });
        });
      },
      askUse(section, take) { askedUse.push(take.folder); },
    };
    const editor = {
      readOnly: [],
      stale: false,
      status: { ok: true },
      host: { projectAttached: false },
      takes: panel,
    };
    const studio = Object.create(Studio.prototype);
    studio.host = { editor };
    studio.view = 'compare';
    studio.switchTake = () => { studio.view = 'take'; };
    studio.chosen = { box: 'a', bridge: false, take: 'takes/t1', usable: true, video: take1.video, inUseVideo: output('active.mp4') };
    studio.comparePlayer = new ComparePlayer({ srcA: '/view/active.mp4', srcB: '/view/t1.mp4', canUseB: true });

    // Start hydrating take1 -> button is busy
    const p1 = studio.useComparedTake();
    assert.equal(studio.comparePlayer.useBButton.getAttribute('aria-busy'), 'true');
    assert.equal(studio.comparePlayer.useBButton.disabled, true);

    // Switch compared Take B mid-hydration -> updateSources resets _useBusy immediately
    studio.chosen = { box: 'a', bridge: false, take: 'takes/t2', usable: true, video: take2.video, inUseVideo: output('active.mp4') };
    studio.comparePlayer.updateSources({ srcA: '/view/active.mp4', srcB: '/view/t2.mp4', canUseB: true });
    assert.equal(studio.comparePlayer.useBButton.getAttribute('aria-busy'), 'false');
    assert.equal(studio.comparePlayer.useBButton.disabled, false);

    // Start hydrating take2 -> allowed (not blocked by stale take1 hydration)
    const p2 = studio.useComparedTake();
    assert.equal(studio.comparePlayer.useBButton.getAttribute('aria-busy'), 'true');

    // Old take1 hydration resolves first -> must NOT clear take2's busy state or promote take1
    resolvers[0]();
    assert.equal(await p1, false);
    assert.equal(studio.comparePlayer.useBButton.getAttribute('aria-busy'), 'true');
    assert.equal(askedUse.length, 0);

    // Now take2 hydration resolves -> promotes take2 and clears busy state
    resolvers[1]();
    assert.equal(await p2, true);
    assert.equal(studio.comparePlayer.useBButton.getAttribute('aria-busy'), 'false');
    assert.deepEqual(askedUse, ['takes/t2']);

    // exitCompare mid-hydration clears busy state and cancels promotion
    panel.list = null;
    const p3 = studio.useComparedTake();
    assert.equal(studio.comparePlayer.useBButton.getAttribute('aria-busy'), 'true');
    studio.exitCompare();
    assert.equal(studio.comparePlayer.useBButton.getAttribute('aria-busy'), 'false');
    resolvers[2]();
    assert.equal(await p3, false);
    assert.deepEqual(askedUse, ['takes/t2']);
  } finally {
    media.restore();
  }
});

test('Non-scrubber range sliders remain editable targets and block Studio.key() ArrowLeft/Delete/Space', () => {
  const media = makeMediaDom();
  const prevActive = Object.getOwnPropertyDescriptor(document, 'activeElement');
  try {
    const bridgeSlider = document.createElement('input');
    bridgeSlider.type = 'range';
    bridgeSlider.className = 'h3cb-split-slider';

    const seqScrubber = document.createElement('input');
    seqScrubber.type = 'range';
    seqScrubber.className = 'h3csp-scrubber';

    const player = new ComparePlayer({ srcA: '/a.mp4', srcB: '/b.mp4' });

    // Non-scrubber range slider is treated as editable, not a playback scrubber, and passes Space natively
    assert.equal(isEditableTarget(bridgeSlider), true);
    assert.equal(isPlaybackScrubber(bridgeSlider), false);
    assert.equal(shouldNativeSpacePassThrough(bridgeSlider), true);

    // Playback scrubbers are classified by isPlaybackScrubber so Space and J/K/L work while focused
    assert.equal(isPlaybackScrubber(player.scrubber), true);
    assert.equal(shouldNativeSpacePassThrough(player.scrubber), false);
    assert.equal(isPlaybackScrubber(seqScrubber), true);
    assert.equal(shouldNativeSpacePassThrough(seqScrubber), false);

    // Studio.key() must NOT intercept ArrowLeft, ArrowRight, Delete, Backspace, Space, or J/K/L on a non-scrubber range slider
    let stepped = 0;
    let deleted = 0;
    let toggled = 0;
    let shuttled = 0;
    const studio = Object.create(Studio.prototype);
    studio.root = document.createElement('div');
    studio.root.hidden = false;
    studio.focusPage = null;
    studio.host = {
      editor: {
        deleteSelected() { deleted += 1; },
        removeBox() { deleted += 1; },
        removePatch() { deleted += 1; },
      },
    };
    studio.stepFrames = () => { stepped += 1; };
    studio.togglePlayback = () => { toggled += 1; };
    studio.shuttle = () => { shuttled += 1; };
    studio.isTimelineExpanded = () => false;

    Object.defineProperty(document, 'activeElement', { value: bridgeSlider, configurable: true });
    const makeKeyEvent = (key, code = key) => {
      let prevented = false;
      let stopped = false;
      return {
        key,
        code,
        target: bridgeSlider,
        ctrlKey: false,
        metaKey: false,
        altKey: false,
        shiftKey: false,
        repeat: false,
        isComposing: false,
        get defaultPrevented() { return prevented; },
        preventDefault() { prevented = true; },
        stopPropagation() { stopped = true; },
        get stopped() { return stopped; },
      };
    };

    for (const [key, code] of [
      ['ArrowLeft', 'ArrowLeft'],
      ['ArrowRight', 'ArrowRight'],
      ['Delete', 'Delete'],
      ['Backspace', 'Backspace'],
      [' ', 'Space'],
      ['j', 'KeyJ'],
      ['k', 'KeyK'],
      ['l', 'KeyL'],
    ]) {
      const ev = makeKeyEvent(key, code);
      studio.key(ev);
      assert.equal(ev.defaultPrevented, false, `Studio.key() must not intercept ${key} on non-scrubber range slider`);
    }
    assert.equal(stepped, 0);
    assert.equal(deleted, 0);
    assert.equal(toggled, 0);
    assert.equal(shuttled, 0);
    player.destroy();
  } finally {
    if (prevActive) Object.defineProperty(document, 'activeElement', prevActive);
    else delete document.activeElement;
    media.restore();
  }
});

test('Leaving compare view via setView(), switchTake(), or close() mid-hydration cancels Take B promotion', async () => {
  const media = makeMediaDom();
  try {
    const savedTake = { folder: 'takes/t1', created: '2026-12-19T10:01:00', seed: 101, usable: true, video: output('t1.mp4') };
    const build = () => {
      const resolvers = [];
      const askedUse = [];
      const panel = {
        list: null,
        boxSection: { kind: 'box', confirm: false },
        bridgeSection: { kind: 'bridge', confirm: false },
        ask() {
          return new Promise((resolve) => {
            resolvers.push(() => {
              panel.list = { box: 'a', found: { ok: true, box: { takes: [savedTake] }, bridge: { takes: [] } } };
              resolve();
            });
          });
        },
        askUse(section, take) { askedUse.push(take.folder); },
      };
      const editor = {
        readOnly: [],
        stale: false,
        status: { ok: true },
        host: { projectAttached: false },
        takes: panel,
      };
      const studio = Object.create(Studio.prototype);
      studio.root = document.createElement('div');
      studio.root.hidden = false;
      studio.host = { editor };
      studio.view = 'compare';
      studio.refresh = () => {};
      studio.activePlayer = () => studio.comparePlayer;
      studio._mediaOf = () => null;
      studio.chosen = { box: 'a', bridge: false, take: 'takes/t1', usable: true, video: savedTake.video, inUseVideo: output('active.mp4') };
      studio.comparePlayer = new ComparePlayer({ srcA: '/view/active.mp4', srcB: '/view/t1.mp4', canUseB: true });
      return { studio, resolvers, askedUse };
    };

    // 1. setView('take') mid-hydration cancels promotion and clears busy state
    {
      const { studio, resolvers, askedUse } = build();
      const p = studio.useComparedTake();
      assert.equal(studio.comparePlayer.useBButton.getAttribute('aria-busy'), 'true');
      studio.setView('take');
      assert.equal(studio.comparePlayer.useBButton.getAttribute('aria-busy'), 'false');
      resolvers[0]();
      assert.equal(await p, false);
      assert.equal(askedUse.length, 0);
    }

    // 2. switchTake() mid-hydration (delegates to setView) cancels promotion
    {
      const { studio, resolvers, askedUse } = build();
      const p = studio.useComparedTake();
      studio.switchTake();
      assert.equal(studio.view, 'take');
      assert.equal(studio.comparePlayer.useBButton.getAttribute('aria-busy'), 'false');
      resolvers[0]();
      assert.equal(await p, false);
      assert.equal(askedUse.length, 0);
    }

    // 3. close() mid-hydration cancels promotion even if view stays 'compare'
    {
      const { studio, resolvers, askedUse } = build();
      studio.host.history = { endGroup() {} };
      studio.historyDialog = { close() {} };
      studio.closeShortcutsDialog = () => {};
      studio.hideConflictBanner = () => {};
      studio.hidePersistenceErrorBanner = () => {};
      studio.hideModelPreflightBanner = () => {};
      studio.hideSyncNotice = () => {};
      studio.hideActivity = () => {};
      studio.snapshot = () => ({});
      studio.giveBack = () => { studio.host = null; };
      const p = studio.useComparedTake();
      studio.close();
      assert.equal(studio.comparePlayer.useBButton.getAttribute('aria-busy'), 'false');
      resolvers[0]();
      assert.equal(await p, false);
      assert.equal(askedUse.length, 0);
    }
  } finally {
    media.restore();
  }
});

test('Studio.showCompare() syncs transport on fresh mount when clearing reverse shuttle, and ComparePlayer tolerates throwing playbackRate setters', () => {
  const media = makeMediaDom();
  try {
    // 1. Fresh mount with reverse shuttle (-2) stops reverse shuttle AND still calls syncTransport()
    const studio = Object.create(Studio.prototype);
    for (const name of [
      'screen', 'badge', 'hint', 'fullButton', 'takeButton', 'switchButton',
      'fullLinks', 'takeLinks', 'takeOpen', 'takeDownload', 'pinButton',
      'pinMenu', 'pinNote', 'soundtrackNote', 'exportStatus', 'exportProgress', 'exportMessage',
    ]) {
      studio[name] = document.createElement('div');
    }
    let transportSyncs = 0;
    let stoppedReverse = 0;
    studio.syncTransport = () => { transportSyncs += 1; };
    studio._stopReverseShuttle = () => {
      stoppedReverse += 1;
      studio.shuttleSpeed = 0;
    };
    studio.view = 'compare';
    studio.comparePlayer = null;
    studio.sequencePlayer = null;
    studio.playbackRate = 1;
    studio.shuttleSpeed = -2;
    studio._compareLayout = 'wipe';
    studio._compareWipe = 50;
    studio._compareAudio = 'a';
    studio._compareSwapped = false;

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

    studio.refreshPlayer(idleWatch());
    assert.equal(stoppedReverse, 1);
    assert.equal(studio.shuttleSpeed, 0);
    assert.ok(transportSyncs > 0, 'syncTransport() must still run after _stopReverseShuttle() zeroes shuttleSpeed');

    // 2. ComparePlayer wraps defaultPlaybackRate / playbackRate assignments in try/catch
    const player = new ComparePlayer({ srcA: '/a.mp4', srcB: '/b.mp4' });
    const throwingVideo = {
      paused: true,
      duration: 5,
      currentTime: 0,
      readyState: 4,
      play() { return Promise.resolve(); },
      pause() {},
      get defaultPlaybackRate() { return 1; },
      set defaultPlaybackRate(_v) { throw new Error('NotSupportedError'); },
      get playbackRate() { return 1; },
      set playbackRate(_v) { throw new Error('NotSupportedError'); },
    };
    assert.doesNotThrow(() => { player._applyVideoRate(throwingVideo, 4); });
    const origA = player.videoA;
    const origB = player.videoB;
    player.videoA = throwingVideo;
    player.videoB = throwingVideo;
    assert.doesNotThrow(() => { player.playbackRate = 4; });
    assert.doesNotThrow(() => { player.play(); });
    player.videoA = origA;
    player.videoB = origB;
    player.destroy();
  } finally {
    media.restore();
  }
});

test('ComparePlayer inline Play/Pause and -1f/+1f controls sync videoA/videoB, ARIA state, and Studio transport', () => {
  const media = makeMediaDom();
  try {
    let stateChanges = 0;
    const timeChanges = [];
    const player = new ComparePlayer({
      srcA: '/view/a.mp4',
      srcB: '/view/b.mp4',
      onStateChange: () => { stateChanges += 1; },
      onTimeChange: (t) => { timeChanges.push(t); },
    });

    // Native video controls stay disabled on both elements
    assert.equal(player.videoA.controls, false);
    assert.equal(player.videoB.controls, false);

    // Inline playback controls live inside .h3ccmp-scrubber-bar
    assert.equal(player.scrubberBar.children[0], player.playbackGroup);
    assert.equal(player.playButton.getAttribute('aria-label'), 'Play');
    assert.equal(player.playButton.getAttribute('aria-pressed'), 'false');
    assert.equal(player.playButton.dataset.toggleIcon, 'play');
    assert.equal(player.stepBackButton.textContent, '-1f');
    assert.equal(player.stepForwardButton.textContent, '+1f');

    // Click inline Play button -> plays both videos and updates button state
    player.playButton.click();
    assert.equal(player.paused, false);
    assert.equal(player.videoA.paused, false);
    assert.equal(player.videoB.paused, false);
    assert.equal(player.playButton.getAttribute('aria-label'), 'Play');
    assert.equal(player.playButton.title, 'Pause (Space)');
    assert.equal(player.playButton.getAttribute('aria-pressed'), 'true');
    assert.equal(player.playButton.dataset.toggleIcon, 'pause');
    assert.ok(stateChanges > 0);

    // Clicking +1f while playing pauses playback first and steps both videos by 1 / COMPARE_FPS
    player.seek(1.0);
    player.play();
    assert.equal(player.paused, false);
    player.stepForwardButton.click();
    assert.equal(player.paused, true);
    assert.equal(player.videoA.paused, true);
    assert.equal(player.videoB.paused, true);
    assert.equal(player.playButton.getAttribute('aria-pressed'), 'false');
    assert.equal(player.playButton.getAttribute('aria-label'), 'Play');
    assert.equal(player.playButton.title, 'Play (Space)');
    assert.ok(Math.abs(player.videoA.currentTime - (1.0 + 1 / COMPARE_FPS)) < 1e-6);
    assert.ok(Math.abs(player.videoB.currentTime - (1.0 + 1 / COMPARE_FPS)) < 1e-6);
    assert.ok(Math.abs(timeChanges.at(-1) - (1.0 + 1 / COMPARE_FPS)) < 1e-6);

    // Clicking -1f steps both videos back by 1 / COMPARE_FPS and clamps at 0
    player.stepBackButton.click();
    assert.ok(Math.abs(player.videoA.currentTime - 1.0) < 1e-6);
    assert.ok(Math.abs(player.videoB.currentTime - 1.0) < 1e-6);
    player.seek(0);
    player.stepBackButton.click();
    assert.equal(player.videoA.currentTime, 0);
    assert.equal(player.videoB.currentTime, 0);

    // External videoA play/pause/ended events keep inline Play/Pause button synchronized
    player.videoA._paused = false;
    player.videoA.dispatchEvent(new CustomEvent('play'));
    assert.equal(player.playButton.getAttribute('aria-pressed'), 'true');
    assert.equal(player.playButton.getAttribute('aria-label'), 'Play');
    assert.equal(player.playButton.title, 'Pause (Space)');
    assert.equal(player.playButton.dataset.toggleIcon, 'pause');

    player.videoA._paused = true;
    player.videoA.dispatchEvent(new CustomEvent('ended'));
    assert.equal(player.playButton.getAttribute('aria-pressed'), 'false');
    assert.equal(player.playButton.getAttribute('aria-label'), 'Play');
    assert.equal(player.playButton.title, 'Play (Space)');
    assert.equal(player.playButton.dataset.toggleIcon, 'play');

    // Clicking inline Play button inside Studio syncs desktop StageTransport
    const studio = Object.create(Studio.prototype);
    studio.screen = document.createElement('div');
    let transportSyncs = 0;
    let playheadSyncs = 0;
    studio.syncTransport = () => { transportSyncs += 1; };
    studio.syncPlayhead = () => { playheadSyncs += 1; };
    studio.syncVideoLoop = () => {};
    studio._effectivePlaybackRate = () => 1;
    studio.shuttleSpeed = 0;
    studio.comparePlayer = null;
    const mounted = studio.showCompare('/view/a.mp4', '/view/b.mp4', { boxId: 'b1' });
    const syncsBefore = transportSyncs;
    mounted.playButton.click();
    assert.equal(mounted.paused, false);
    assert.ok(transportSyncs > syncsBefore, 'inline Play syncs desktop StageTransport');
    const playheadsBefore = playheadSyncs;
    mounted.stepForwardButton.click();
    assert.equal(mounted.paused, true);
    assert.ok(playheadSyncs > playheadsBefore, 'inline +1f syncs Studio playhead');

    mounted.destroy();
    player.destroy();
  } finally {
    media.restore();
  }
});

test('ComparePlayer.updateSources() preserves active playhead by default, clamps to new duration, and resets on preserveTime: false', () => {
  const media = makeMediaDom();
  try {
    // 1. Initial construction starts at 0.0s with no pending restore time
    const player = new ComparePlayer({ srcA: '/view/a1.mp4', srcB: '/view/b1.mp4' });
    assert.equal(player._pendingTimeA, null);
    assert.equal(player._pendingTimeB, null);
    assert.equal(player.videoA.currentTime, 0);
    assert.equal(player.videoB.currentTime, 0);

    // 2. Updating srcA while at 1.75s sets _pendingTimeA = 1.75 and restores videoA & videoB on loadedmetadata
    player.videoA.duration = 4.0;
    player.videoB.duration = 4.0;
    player.seek(1.75);
    assert.equal(player.videoA.currentTime, 1.75);
    assert.equal(player.videoB.currentTime, 1.75);

    player.updateSources({ srcA: '/view/a2.mp4' });
    assert.equal(player._pendingTimeA, 1.75);
    // Simulate browser resetting currentTime to 0 when src changes
    player.videoA._currentTime = 0;
    player.videoB._currentTime = 0;
    player.videoA.duration = 4.0;
    player.videoA.dispatchEvent(new CustomEvent('loadedmetadata'));
    assert.equal(player._pendingTimeA, null);
    assert.equal(player.videoA.currentTime, 1.75);
    assert.equal(player.videoB.currentTime, 1.75);

    // 3. Restored timestamp clamps to shorter duration on loadedmetadata
    player.updateSources({ srcA: '/view/a3.mp4', srcB: '/view/b2.mp4' });
    assert.equal(player._pendingTimeA, 1.75);
    assert.equal(player._pendingTimeB, 1.75);
    player.videoA._currentTime = 0;
    player.videoB._currentTime = 0;
    player.videoA.duration = 1.25;
    player.videoB.duration = 1.1;
    player.videoA.dispatchEvent(new CustomEvent('loadedmetadata'));
    player.videoB.dispatchEvent(new CustomEvent('loadedmetadata'));
    assert.equal(player.videoA.currentTime, 1.25);
    assert.equal(player.videoB.currentTime, 1.1);

    // 4. preserveTime: false resets to 0.0s
    player.videoA.duration = 4.0;
    player.videoB.duration = 4.0;
    player.seek(2.4);
    player.updateSources({ srcA: '/view/other-a.mp4', srcB: '/view/other-b.mp4', preserveTime: false });
    assert.equal(player.videoA.currentTime, 0);
    assert.equal(player.videoB.currentTime, 0);
    player.videoA.dispatchEvent(new CustomEvent('loadedmetadata'));
    player.videoB.dispatchEvent(new CustomEvent('loadedmetadata'));
    assert.equal(player.videoA.currentTime, 0);
    assert.equal(player.videoB.currentTime, 0);

    // 5. Studio.showCompare() preserves time on same-clip refresh and resets on clip change
    const studio = Object.create(Studio.prototype);
    studio.screen = document.createElement('div');
    studio.syncTransport = () => {};
    studio.syncPlayhead = () => {};
    studio.syncVideoLoop = () => {};
    studio._effectivePlaybackRate = () => 1;
    studio.shuttleSpeed = 0;
    studio.comparePlayer = null;

    const cmp = studio.showCompare('/view/clip1-a.mp4', '/view/clip1-b.mp4', { boxId: 'clip-1' });
    cmp.seek(2.2);
    // Same clip, refreshed Take A -> preserves 2.2s
    studio.showCompare('/view/clip1-a-new.mp4', '/view/clip1-b.mp4', { boxId: 'clip-1' });
    assert.equal(cmp._pendingTimeA, 2.2);
    cmp.videoA._currentTime = 0;
    cmp.videoA.dispatchEvent(new CustomEvent('loadedmetadata'));
    assert.equal(cmp.videoA.currentTime, 2.2);

    // Different clip -> resets to 0.0s
    studio.showCompare('/view/clip2-a.mp4', '/view/clip2-b.mp4', { boxId: 'clip-2' });
    assert.equal(cmp.videoA.currentTime, 0);
    assert.equal(cmp.videoB.currentTime, 0);

    cmp.destroy();
    player.destroy();
  } finally {
    media.restore();
  }
});

test('ComparePlayer preserves pending seeks across readyState=0 durationchange, resets symmetrically, and clears on release', () => {
  const media = makeMediaDom();
  try {
    const player = new ComparePlayer({ srcA: '/view/a1.mp4', srcB: '/view/b1.mp4' });
    player.videoA.duration = 4.0;
    player.videoB.duration = 4.0;
    player.seek(2.5);

    // 1. durationchange at readyState=0 with NaN duration must NOT consume _pendingTimeA/_pendingTimeB or flicker scrubber to 0
    player.updateSources({ srcA: '/view/a2.mp4', srcB: '/view/b2.mp4' });
    assert.equal(player._pendingTimeA, 2.5);
    assert.equal(player._pendingTimeB, 2.5);
    player.videoA.readyState = 0;
    player.videoB.readyState = 0;
    player.videoA._currentTime = 0;
    player.videoB._currentTime = 0;
    player.videoA.duration = NaN;
    player.videoB.duration = NaN;
    player.videoA.dispatchEvent(new CustomEvent('durationchange'));
    player.videoB.dispatchEvent(new CustomEvent('durationchange'));
    assert.equal(player._pendingTimeA, 2.5, 'durationchange at readyState=0 keeps _pendingTimeA');
    assert.equal(player._pendingTimeB, 2.5, 'durationchange at readyState=0 keeps _pendingTimeB');
    assert.equal(player.timeCurrentEl.textContent, '00:02.12 · f60', 'scrubber readout does not flicker to 00:00.00');

    // Step buttons are disabled and stepFrames() is a no-op when duration <= 0
    assert.equal(player.stepBackButton.disabled, true);
    assert.equal(player.stepForwardButton.disabled, true);
    player.stepFrames(1);
    assert.equal(player._pendingTimeA, 2.5, 'stepFrames does not advance unboundedly before metadata');

    // Once metadata arrives with finite duration and readyState >= 1, pending seeks apply and clamp
    player.videoA.readyState = 1;
    player.videoB.readyState = 1;
    player.videoA.duration = 1.5;
    player.videoB.duration = 1.2;
    player.videoA.dispatchEvent(new CustomEvent('loadedmetadata'));
    player.videoB.dispatchEvent(new CustomEvent('loadedmetadata'));
    assert.equal(player._pendingTimeA, null);
    assert.equal(player._pendingTimeB, null);
    assert.equal(player.videoA.currentTime, 1.5);
    assert.equal(player.videoB.currentTime, 1.2);
    assert.equal(player.stepBackButton.disabled, false);
    assert.equal(player.stepForwardButton.disabled, false);

    // 2. srcB-only update with preserveTime: false resets videoA to 0 as well
    player.videoA.duration = 4.0;
    player.videoB.duration = 4.0;
    player.seek(2.0);
    player.updateSources({ srcA: '/view/a2.mp4', srcB: '/view/b3.mp4', preserveTime: false });
    assert.equal(player.videoA.currentTime, 0, 'srcB-only preserveTime:false resets videoA to 0');
    assert.equal(player.videoB.currentTime, 0, 'srcB-only preserveTime:false resets videoB to 0');
    assert.equal(player._pendingTimeA, null);
    assert.equal(player._pendingTimeB, null);

    // 3. Rapid swap back before loadedmetadata (neither src changed) with preserveTime: false clears stale pending seeks
    player.videoA.readyState = 0;
    player.videoB.readyState = 0;
    player._pendingTimeA = 3.0;
    player._pendingTimeB = 3.0;
    player.updateSources({ srcA: '/view/a2.mp4', srcB: '/view/b3.mp4', preserveTime: false });
    assert.equal(player._pendingTimeA, 0);
    assert.equal(player._pendingTimeB, 0);

    // 4. !srcAChanged && srcBChanged && preserveTime: true while playing leaves _pendingTimeB = null so onMetaB tracks live videoA.currentTime
    player.videoA.readyState = 4;
    player.videoB.readyState = 4;
    player.seek(1.0);
    player.play();
    player.updateSources({ srcA: '/view/a2.mp4', srcB: '/view/b4.mp4', preserveTime: true });
    assert.equal(player._pendingTimeA, null);
    assert.equal(player._pendingTimeB, null, 'does not snapshot stale timestamp for videoB while videoA is live');
    player.videoA._currentTime = 2.25;
    player.videoB._currentTime = 0;
    player.videoB.dispatchEvent(new CustomEvent('loadedmetadata'));
    assert.equal(player.videoB.currentTime, 2.25, 'onMetaB syncs to live videoA.currentTime');

    // 5. release() clears _pendingTimeA and _pendingTimeB before video.load()
    player._pendingTimeA = 1.8;
    player._pendingTimeB = 1.8;
    player.release();
    assert.equal(player._pendingTimeA, null);
    assert.equal(player._pendingTimeB, null);

    player.destroy();
  } finally {
    media.restore();
  }
});

test('ComparePlayer handles emptied while playing, rejected play(), Studio reverse shuttle, and clip-to-patch switch', async () => {
  const media = makeMediaDom();
  try {
    let stateChanges = 0;
    const player = new ComparePlayer({
      srcA: '/view/a1.mp4',
      srcB: '/view/b1.mp4',
      onStateChange: () => { stateChanges += 1; },
    });

    // 1. emptied on videoA while playing stops sync loop, pauses videoB, and updates play button
    player.play();
    assert.equal(player.videoA.paused, false);
    assert.equal(player.videoB.paused, false);
    assert.equal(player.playButton.getAttribute('aria-pressed'), 'true');
    const stateBeforeEmptied = stateChanges;
    player.videoA._paused = true;
    player.videoA.dispatchEvent(new CustomEvent('emptied'));
    assert.equal(player.videoB.paused, true, 'emptied pauses videoB');
    assert.equal(player.playButton.getAttribute('aria-pressed'), 'false', 'emptied resets playButton aria-pressed');
    assert.ok(stateChanges > stateBeforeEmptied, 'emptied fires onStateChange');

    // 1b. updateSources() with srcAChanged while playing pauses videoB and syncs play button + onStateChange
    player.play();
    assert.equal(player.videoA.paused, false);
    assert.equal(player.videoB.paused, false);
    const stateBeforeSwap = stateChanges;
    player.updateSources({ srcA: '/view/a-swapped.mp4' });
    assert.equal(player.videoA.paused, true, 'srcAChanged while playing pauses videoA');
    assert.equal(player.videoB.paused, true, 'srcAChanged while playing pauses videoB');
    assert.equal(player.playButton.getAttribute('aria-pressed'), 'false', 'srcAChanged while playing resets playButton');
    assert.ok(stateChanges > stateBeforeSwap, 'srcAChanged while playing fires onStateChange');

    // 2. Rejected videoA.play() is caught and resyncs videoB + play button
    const origPlayA = player.videoA.play;
    player.videoA.play = () => {
      player.videoA._paused = true;
      return Promise.reject(Object.assign(new Error('aborted'), { name: 'AbortError' }));
    };
    const stateBeforeReject = stateChanges;
    await player.togglePlayback();
    assert.equal(player.videoB.paused, true, 'rejected play pauses videoB');
    assert.equal(player.playButton.getAttribute('aria-pressed'), 'false', 'rejected play resets playButton');
    assert.ok(stateChanges > stateBeforeReject, 'rejected play fires onStateChange');
    player.videoA.play = origPlayA;

    // 3. Studio reverse shuttle stops on inline Play and inline -1f/+1f; clip <-> patch switch resets playhead and calls syncPlayhead
    const studio = Object.create(Studio.prototype);
    studio.screen = document.createElement('div');
    let reverseStops = 0;
    let playheadSyncs = 0;
    let transportSyncs = 0;
    studio._stopReverseShuttle = () => {
      reverseStops += 1;
      studio.shuttleSpeed = 0;
    };
    studio.chosenLabel = (c) => c?.label || 'Saved';
    studio.syncTransport = () => { transportSyncs += 1; };
    studio.syncPlayhead = () => { playheadSyncs += 1; };
    studio.syncVideoLoop = () => {};
    studio._effectivePlaybackRate = () => 1;
    studio.shuttleSpeed = 0;
    studio.comparePlayer = null;

    const cmp = studio.showCompare('/view/clip1-a.mp4', '/view/clip1-b.mp4', { boxId: 'clip-1', chosen: { label: 'Take 2' } });
    // Reverse shuttle active -> clicking inline +1f stops reverse shuttle
    studio.shuttleSpeed = -2;
    cmp.seek(1.0);
    const stopsBeforeStep = reverseStops;
    cmp.stepForwardButton.click();
    assert.equal(reverseStops, stopsBeforeStep + 1, 'inline +1f stops Studio reverse shuttle');
    assert.equal(studio.shuttleSpeed, 0);

    // Reverse shuttle active -> clicking inline Play stops reverse shuttle
    studio.shuttleSpeed = -2;
    const stopsBeforePlay = reverseStops;
    cmp.playButton.click();
    assert.equal(reverseStops, stopsBeforePlay + 1, 'inline Play stops Studio reverse shuttle');
    assert.equal(studio.shuttleSpeed, 0);
    cmp.pause();

    // Switching from clip take to patch take on same boxId resets playhead and calls syncPlayhead
    cmp.seek(2.1);
    const syncsBeforePatch = playheadSyncs;
    studio.showCompare('/view/patch1-a.mp4', '/view/patch1-b.mp4', { boxId: 'clip-1', chosen: { patch: 'p1', label: 'Patch 1' } });
    assert.equal(cmp.dataset.patch, 'p1');
    assert.equal(cmp.videoA.currentTime, 0, 'clip -> patch switch resets playhead to 0');
    assert.equal(cmp.videoB.currentTime, 0);
    assert.ok(playheadSyncs > syncsBeforePatch, 'clip -> patch switch calls syncPlayhead');

    // Switching from patch p1 to patch p2 on same boxId also resets playhead and calls syncPlayhead
    cmp.seek(1.6);
    const syncsBeforePatch2 = playheadSyncs;
    studio.showCompare('/view/patch2-a.mp4', '/view/patch2-b.mp4', { boxId: 'clip-1', chosen: { patch: 'p2', label: 'Patch 2' } });
    assert.equal(cmp.dataset.patch, 'p2');
    assert.equal(cmp.videoA.currentTime, 0, 'patch p1 -> patch p2 switch resets playhead to 0');
    assert.ok(playheadSyncs > syncsBeforePatch2, 'patch p1 -> patch p2 switch calls syncPlayhead');

    cmp.destroy();
    player.destroy();
  } finally {
    media.restore();
  }
});

test('ComparePlayer Flip mode toggles A/B visibility via button, flipAB(), and stage click while preserving playhead', () => {
  const media = makeMediaDom();
  try {
    const layouts = [];
    const player = new ComparePlayer({
      srcA: '/view/a.mp4',
      srcB: '/view/b.mp4',
      labelA: 'A · Active',
      labelB: 'B · Saved',
      onLayoutChange: (l) => layouts.push(l),
    });
    player.seek(1.5);
    player.play();
    assert.equal(player.paused, false);

    player.flipButton.click();
    assert.equal(player.layout, 'flip');
    assert.equal(player.root.dataset.layout, 'flip');
    assert.equal(player.flipButton.getAttribute('aria-pressed'), 'true');
    assert.equal(player.wipeButton.getAttribute('aria-pressed'), 'false');
    assert.equal(player.sideBySideButton.getAttribute('aria-pressed'), 'false');
    assert.equal(player.divider.hidden, true);
    assert.equal(player.flipSide, 'a');
    assert.equal(player.paneA.hidden, false);
    assert.equal(player.paneB.hidden, true);
    assert.match(player.tagA.textContent, /\(F to flip\)/);
    assert.equal(player.currentTime, 1.5);
    assert.equal(player.paused, false);

    player.flipAB();
    assert.equal(player.flipSide, 'b');
    assert.equal(player.paneA.hidden, true);
    assert.equal(player.paneB.hidden, false);
    assert.match(player.tagB.textContent, /\(F to flip\)/);

    // Stage click flips back to A
    player.stage.dispatchEvent({ type: 'click', target: player.stage });
    assert.equal(player.flipSide, 'a');
    assert.equal(player.paneA.hidden, false);
    assert.equal(player.paneB.hidden, true);
    assert.deepEqual(layouts, ['flip']);

    player.destroy();
  } finally {
    media.restore();
  }
});

test('ComparePlayer Take A / Take B pickers allow arbitrary pairs, auto-swap on collision, and hide when < 2 candidates', () => {
  const media = makeMediaDom();
  try {
    const changes = [];
    const candidates = [
      { key: 'in_use', label: 'Active (seed 10)', isActive: true, usable: true, video: output('t0.mp4'), url: '/view/t0.mp4' },
      { key: 'takes/t1', label: 'Take 1 (seed 11)', isActive: false, usable: true, video: output('t1.mp4'), url: '/view/t1.mp4' },
      { key: 'takes/t2', label: 'Take 2 (seed 12)', isActive: false, usable: true, video: output('t2.mp4'), url: '/view/t2.mp4' },
    ];
    const player = new ComparePlayer({
      srcA: '/view/t0.mp4',
      srcB: '/view/t1.mp4',
      candidates,
      indexA: 0,
      indexB: 1,
      onCandidatesChange: (payload) => changes.push(payload),
    });

    assert.equal(player.pickersGroup.hidden, false);
    assert.equal(player.selectA.value, '0');
    assert.equal(player.selectB.value, '1');

    // Pick Take 2 for slot B (arbitrary pair: Active vs Take 2)
    player.setTakeB(2);
    assert.equal(player.indexA, 0);
    assert.equal(player.indexB, 2);
    assert.equal(player.videoB.getAttribute('src'), '/view/t2.mp4');
    assert.equal(changes.length, 1);
    assert.equal(changes[0].takeB.key, 'takes/t2');

    // Pick Take 1 for slot A (arbitrary pair: Take 1 vs Take 2 — neither active)
    player.setTakeA(1);
    assert.equal(player.indexA, 1);
    assert.equal(player.indexB, 2);
    assert.equal(player.videoA.getAttribute('src'), '/view/t1.mp4');

    // Selecting slot B's current index in slot A auto-swaps slots
    player.setTakeA(2);
    assert.equal(player.indexA, 2);
    assert.equal(player.indexB, 1);
    assert.equal(player.videoA.getAttribute('src'), '/view/t2.mp4');
    assert.equal(player.videoB.getAttribute('src'), '/view/t1.mp4');

    // Updating with < 2 candidates hides pickers cleanly
    player.updateSources({ candidates: [] });
    assert.equal(player.pickersGroup.hidden, true);
    player.destroy();
  } finally {
    media.restore();
  }
});

test('ComparePlayer continuity Lead-in audition supports preceding clip & patch prefix, scrubs across CUT, and releases all 4 video elements', () => {
  const media = makeMediaDom();
  try {
    const editor = {
      state: {
        fps: 24,
        boxes: [
          { id: 'box-1', frames: 81 },
          { id: 'box-2', frames: 81, patches: [{ id: 'p1', in_frame: 36 }] },
        ],
      },
      host: { viewUrl: (f) => `/view/${f.filename}` },
      statusOf(b) {
        if (b.id === 'box-1') return { video: { file: output('clip1.mp4'), frames: 81, fps: 24 } };
        if (b.id === 'box-2') return { video: { file: output('clip2.mp4'), frames: 81, fps: 24 } };
        return null;
      },
    };
    const clipLead = resolvePrecedingLeadIn(editor, { kind: 'box', boxId: 'box-2' });
    assert.equal(clipLead.available, true);
    assert.equal(clipLead.url, '/view/clip1.mp4');
    assert.equal(clipLead.durationSec, DEFAULT_LEAD_IN_SEC);

    const firstClipLead = resolvePrecedingLeadIn(editor, { kind: 'box', boxId: 'box-1' });
    assert.equal(firstClipLead.available, false, 'clip 1 has no preceding clip for lead-in');

    const patchLead = resolvePrecedingLeadIn(editor, { kind: 'patch', boxId: 'box-2', patchId: 'p1' });
    assert.equal(patchLead.available, true);
    assert.equal(patchLead.url, '/view/clip2.mp4');
    assert.equal(patchLead.endSec, 1.5);
    assert.equal(patchLead.durationSec, DEFAULT_LEAD_IN_SEC);

    const leadChanges = [];
    const player = new ComparePlayer({
      srcA: '/view/t0.mp4',
      srcB: '/view/t1.mp4',
      leadIn: clipLead,
      leadInEnabled: false,
      onLeadInChange: (v) => leadChanges.push(v),
    });
    player.videoA.duration = 4.0;
    player.videoB.duration = 4.0;

    assert.equal(player.leadInButton.hidden, false);
    assert.equal(player.leadInButton.getAttribute('aria-pressed'), 'false');
    assert.equal(player.cutTickEl.hidden, true);

    player.toggleLeadIn();
    assert.equal(player.leadInEnabled, true);
    assert.equal(player.leadInButton.getAttribute('aria-pressed'), 'true');
    assert.equal(player.cutTickEl.hidden, false);
    assert.deepEqual(leadChanges, [true]);

    // Seek into lead-in window (virtualTime = 0.4s < 1.0s)
    player.seekVirtual(0.4);
    assert.equal(player.inLeadInPhase, true);
    assert.equal(player.leadWrapA.hidden, false);
    assert.equal(player.leadWrapB.hidden, true, 'wipe mode shows single full-frame lead-in overlay');
    player.setLayout('side-by-side');
    assert.equal(player.leadWrapB.hidden, false, 'side-by-side mode shows both lead-in overlays');
    player.setLayout('wipe');
    assert.equal(player.videoA.muted, true, 'take audio muted during lead-in');
    assert.equal(player.videoB.muted, true);

    // Seek past CUT into take window (virtualTime = 2.2s -> take time 1.2s)
    player.seekVirtual(2.2);
    assert.equal(player.inLeadInPhase, false);
    assert.equal(player.leadWrapA.hidden, true);
    assert.equal(player.leadWrapB.hidden, true);
    assert.ok(Math.abs(player.currentTime - 1.2) < 0.01);

    // release() releases all 4 video elements (videoA, videoB, leadVideoA, leadVideoB)
    player.release();
    assert.equal(player.videoA.getAttribute('src'), null);
    assert.equal(player.videoB.getAttribute('src'), null);
    assert.equal(player.leadVideoA.getAttribute('src'), null);
    assert.equal(player.leadVideoB.getAttribute('src'), null);
    player.destroy();
  } finally {
    media.restore();
  }
});

test('ComparePlayer highlights [In, Out] range on scrubber and enforces range loop bounds', () => {
  const media = makeMediaDom();
  try {
    const player = new ComparePlayer({
      srcA: '/view/a.mp4',
      srcB: '/view/b.mp4',
    });
    player.videoA.duration = 4.0;
    player.videoB.duration = 4.0;
    player.setRange({ inFrame: 24, outFrame: 60, fps: 24 });
    assert.equal(player.rangeFillEl.hidden, false);
    const bounds = player._loopBoundsSec();
    assert.equal(bounds.startSec, 1.0);
    assert.equal(bounds.endSec, 2.5);
    assert.equal(bounds.isSubRange, true);

    player.setRange(null);
    assert.equal(player.rangeFillEl.hidden, true);
    assert.equal(player._loopBoundsSec().startSec, 0);
    assert.equal(player._loopBoundsSec().isSubRange, false);
    player.destroy();
  } finally {
    media.restore();
  }
});

test('Studio unifies Takes header Compare A/B, per-take Compare, and Stage toolbar Compare A/B with persisted prefs and keyboard shortcuts', async () => {
  const media = makeMediaDom();
  try {
    const take = (n) => ({
      folder: `takes/t${n}`, created: `2026-12-19T10:0${n}:00`, seed: 100 + n, usable: true,
      video: output(`t${n}.mp4`),
    });
    const takesResponse = {
      ok: true,
      bridge: null,
      box: { in_use: take(0), takes: [take(1), take(2)], warnings: [] },
    };
    const editor = {
      state: { fps: 24, boxes: [{ id: 'box-1', frames: 81 }, { id: 'box-2', frames: 81 }] },
      selected: 1,
      stale: false,
      activeTab: 'takes',
      status: {
        ok: true,
        boxes: [
          { id: 'box-1', status: 'done', video: { file: output('clip1.mp4'), frames: 81, fps: 24 } },
          { id: 'box-2', status: 'done', video: { file: output('t0.mp4'), frames: 81, fps: 24 } },
        ],
      },
      host: {
        projectAttached: false,
        takes: async () => takesResponse,
        viewUrl: (f) => `/view/${f.filename}`,
      },
      box() { return this.state.boxes[this.selected]; },
      statusOf(box) { return this.status.boxes.find((item) => item.id === box?.id); },
      activeRange() { return null; },
    };
    const panel = new TakesPanel(editor);
    editor.takes = panel;
    panel.render();
    await settle();

    // 1. Takes section header Compare A/B dispatches h3c-compare-take with candidates & default pair (no modal)
    let headerDetail = null;
    panel.root.addEventListener('h3c-compare-take', (ev) => { headerDetail = ev.detail; });
    assert.equal(panel.boxSection.compareButton.hidden, false);
    panel.boxSection.compareButton.click();
    assert.ok(headerDetail, 'Takes header Compare A/B dispatches h3c-compare-take');
    assert.equal(headerDetail.openedModal, undefined, 'no modal is opened');
    assert.equal(headerDetail.candidates.length, 3);
    assert.equal(headerDetail.indexA, 0);
    assert.equal(headerDetail.indexB, 1);

    // 2. Stage toolbar switchTake() launches inline ComparePlayer even when studio.chosen is null
    const studio = Object.create(Studio.prototype);
    studio.root = document.createElement('div');
    studio.screen = document.createElement('div');
    studio.host = { editor, viewUrl: (f) => `/view/${f.filename}` };
    studio.view = 'take';
    studio.chosen = null;
    studio.comparePlayer = null;
    studio.focusPage = null;
    studio._compareLayout = 'wipe';
    studio._compareWipe = 50;
    studio._compareAudio = 'a';
    studio._compareSwapped = false;
    studio._compareLeadIn = false;
    studio.activePlayer = () => studio.comparePlayer ? { kind: 'compare', player: studio.comparePlayer } : null;
    studio._mediaOf = () => null;
    studio._isMediaPlaying = () => false;
    studio.setScreen = (node) => { studio.screen.replaceChildren(node); };
    studio.chosenLabel = (c) => c?.label || 'Saved';
    studio.syncTransport = () => {};
    studio.syncPlayhead = () => {};
    studio.syncVideoLoop = () => {};
    studio._effectivePlaybackRate = () => 1;
    studio.shuttleSpeed = 0;
    studio.shortcutMode = () => studio._shortcutMode ?? 'single';
    studio.setView = (next) => {
      studio.view = next;
      if (next === 'compare' && studio.chosen) {
        studio.showCompare(
          studio.host.viewUrl(studio.chosen.videoA ?? studio.chosen.inUseVideo),
          studio.host.viewUrl(studio.chosen.video),
          { chosen: studio.chosen, boxId: studio.chosen.box, canUseB: studio._canUseComparedTake(studio.chosen) },
        );
      }
    };

    studio.switchTake();
    assert.equal(studio.view, 'compare');
    assert.ok(studio.comparePlayer, 'Stage toolbar Compare A/B mounts inline ComparePlayer');
    assert.equal(studio.comparePlayer.candidates.length, 3);

    // 3. Stage keyboard shortcuts: 3 -> flip, F -> flipAB, S -> swap, P -> leadIn, M -> mute; Tab never flips
    const press = (key, extra = {}) => {
      const ev = {
        type: 'keydown',
        key,
        code: extra.code || '',
        ctrlKey: false,
        metaKey: false,
        altKey: false,
        shiftKey: false,
        repeat: false,
        isComposing: false,
        defaultPrevented: false,
        target: studio.root,
        preventDefault() { this.defaultPrevented = true; },
        stopPropagation() {},
        ...extra,
      };
      studio.key(ev);
      return ev;
    };
    press('3', { code: 'Digit3' });
    assert.equal(studio.comparePlayer.layout, 'flip');
    assert.equal(studio._compareLayout, 'flip');

    const sideBefore = studio.comparePlayer.flipSide;
    press('Tab', { code: 'Tab' });
    assert.equal(studio.comparePlayer.flipSide, sideBefore, 'Tab must never flip A/B');

    press('f', { code: 'KeyF' });
    assert.notEqual(studio.comparePlayer.flipSide, sideBefore, 'F flips A/B');

    press('s', { code: 'KeyS' });
    assert.equal(studio.comparePlayer.swapped, true);
    assert.equal(studio._compareSwapped, true);

    press('p', { code: 'KeyP' });
    assert.equal(studio.comparePlayer.leadInEnabled, true);
    assert.equal(studio._compareLeadIn, true);

    press('m', { code: 'KeyM' });
    assert.equal(studio.comparePlayer.audioSource, 'mute');
    assert.equal(studio._compareAudio, 'mute');

    // shortcutMode = 'off' disables single-character compare shortcuts
    studio._shortcutMode = 'off';
    const sideInOff = studio.comparePlayer.flipSide;
    press('f', { code: 'KeyF' });
    assert.equal(studio.comparePlayer.flipSide, sideInOff, 'F ignored when shortcutMode is off');
    studio._shortcutMode = 'single';

    // 4. Switching Take B to the active take disables Use Take B
    studio.comparePlayer.setTakeB(0);
    assert.equal(studio.chosen.isActiveB, true);
    assert.equal(studio._canUseComparedTake(studio.chosen), false);
    assert.equal(studio.comparePlayer.useBButton.disabled, true);

    // 5. Preferences persist when exiting and re-opening compare
    studio.comparePlayer.destroy();
    studio.comparePlayer = null;
    studio.screen.replaceChildren();
    studio.setView('compare');
    assert.equal(studio.comparePlayer.layout, 'flip');
    assert.equal(studio.comparePlayer.swapped, true);
    assert.equal(studio.comparePlayer.leadInEnabled, true);
    assert.equal(studio.comparePlayer.audioSource, 'mute');

    studio.comparePlayer.destroy();
  } finally {
    media.restore();
  }
});

test('ComparePlayer structures controls into primary and secondary rows with dynamic overflow fade cues', () => {
  const media = makeMediaDom();
  try {
    const player = new ComparePlayer({
      srcA: '/view/a.mp4',
      srcB: '/view/b.mp4',
      labelA: 'A · Active',
      labelB: 'B · Saved',
    });

    assert.equal(player.controls.getAttribute('role'), 'toolbar');
    assert.equal(player.controls.children.length, 2);
    assert.equal(player.controls.children[0], player.controlsPrimary);
    assert.equal(player.controls.children[1], player.controlsSecondary);

    // Primary row contains layout modes, Use Take B, and Exit
    assert.ok(buttonNamed(player.controlsPrimary, 'Wipe'));
    assert.ok(buttonNamed(player.controlsPrimary, 'Side-by-side'));
    assert.ok(buttonNamed(player.controlsPrimary, 'Flip'));
    assert.ok(buttonNamed(player.controlsPrimary, 'Use Take B'));
    assert.ok(buttonNamed(player.controlsPrimary, 'Exit'));

    // Secondary row contains wipe presets, pickers, Lead-in, Audio, and Swap A/B
    assert.ok(buttonNamed(player.controlsSecondary, '-5%'));
    assert.ok(buttonNamed(player.controlsSecondary, '50%'));
    assert.ok(buttonNamed(player.controlsSecondary, '+5%'));
    assert.ok(buttonNamed(player.controlsSecondary, 'Lead-in'));
    assert.ok(buttonNamed(player.controlsSecondary, 'Mute'));
    assert.ok(buttonNamed(player.controlsSecondary, 'Swap A/B'));
    assert.equal(player.controlsSecondaryTrack.contains(player.pickersGroup), true);

    // Simulate horizontal overflow in secondary track
    const track = player.controlsSecondaryTrack;
    track.scrollWidth = 620;
    track.clientWidth = 340;
    track.scrollLeft = 0;
    player._syncSecondaryOverflow();
    assert.equal(player.controlsSecondary.dataset.overflowLeft, 'false');
    assert.equal(player.controlsSecondary.dataset.overflowRight, 'true');

    // Scroll halfway -> both left and right cues active
    track.scrollLeft = 120;
    track.dispatchEvent(new CustomEvent('scroll'));
    assert.equal(player.controlsSecondary.dataset.overflowLeft, 'true');
    assert.equal(player.controlsSecondary.dataset.overflowRight, 'true');

    // Scroll to end -> only left cue active
    track.scrollLeft = 280;
    track.dispatchEvent(new CustomEvent('scroll'));
    assert.equal(player.controlsSecondary.dataset.overflowLeft, 'true');
    assert.equal(player.controlsSecondary.dataset.overflowRight, 'false');

    // Resize wider so no overflow -> both cues off
    track.clientWidth = 700;
    track.scrollLeft = 0;
    player._syncSecondaryOverflow();
    assert.equal(player.controlsSecondary.dataset.overflowLeft, 'false');
    assert.equal(player.controlsSecondary.dataset.overflowRight, 'false');

    player.destroy();
    assert.equal(player._overflowListeners.length, 0);
  } finally {
    media.restore();
  }
});

test('Studio.showCompare() clears and hides Studio preview badge and exit restores it on render()', () => {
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

    const activeFile = output('active.mp4');
    const savedFile = output('saved.mp4');
    const editor = {
      selected: 0,
      playheadFrame: 0,
      state: { boxes: [{ id: 'box-1', frames: 48, trim_in: 0, trim_out: 48 }] },
      status: { ok: true, boxes: [{ id: 'box-1', status: 'stale', reason: 'prompt changed', video: { file: activeFile } }] },
      fullLink: Object.assign(document.createElement('a'), { hidden: true }),
      cast: { pinTargets: () => [] },
      takes: {
        list: { box: 'box-1', found: { ok: true, box: { in_use: { video: activeFile }, takes: [{ folder: 'takes/t1', video: savedFile, usable: true }] } } },
        boxSection: { kind: 'box', confirm: null },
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

    studio.badge.textContent = 'Instant preview · 5 clips';
    studio.badge.hidden = false;

    const player = studio.showCompare('/view/active.mp4', '/view/saved.mp4', {
      boxId: 'box-1',
    });
    assert.ok(player);
    assert.equal(studio.badge.textContent, '', 'showCompare() clears badge text immediately');
    assert.equal(studio.badge.hidden, true, 'showCompare() hides badge immediately');

    // Calling showCompare() again while badge was mutated also keeps it hidden
    studio.badge.textContent = 'Stale badge';
    studio.badge.hidden = false;
    studio.showCompare('/view/active.mp4', '/view/saved2.mp4', { boxId: 'box-1' });
    assert.equal(studio.badge.textContent, '');
    assert.equal(studio.badge.hidden, true);

    // Exiting compare mode restores Studio's normal preview badge on the next render() cycle
    studio.view = 'compare';
    studio.exitCompare();
    assert.equal(studio.view, 'take');
    assert.equal(studio.badge.hidden, false);
    assert.match(studio.badge.textContent, /Outdated take — prompt changed/);

    studio.comparePlayer?.destroy?.();
  } finally {
    media.restore();
  }
});

test('ComparePlayer surfaces per-pane error overlay with Retry on videoA, videoB, leadVideoA, and leadVideoB errors', () => {
  const media = makeMediaDom();
  try {
    const player = new ComparePlayer({
      srcA: '/view/a.mp4',
      srcB: '/view/b.mp4',
      labelA: 'A · Active',
      labelB: 'B · Saved',
      leadIn: { available: true, clipNumber: 1, url: '/view/lead.mp4', startSec: 0, endSec: 1, durationSec: 1, fps: 24 },
      leadInEnabled: true,
    });

    assert.equal(player.errorOverlayA.hidden, true);
    assert.equal(player.errorOverlayB.hidden, true);

    // 1. videoA error -> shows pane A overlay with labelA and Retry button; Retry reloads videoA and loadedmetadata clears it
    player.setLeadIn(false);
    player.videoA.error = { code: 3 };
    player.videoA.dispatchEvent(new CustomEvent('error'));
    assert.equal(player.errorOverlayA.hidden, false);
    assert.equal(player.errorOverlayB.hidden, true);
    assert.equal(player.errorOverlayA.getAttribute('role'), 'alert');
    assert.match(player.errorTitleA.textContent, /A · Active/);
    assert.match(player.errorDetailA.textContent, /decoded/i);
    assert.equal(player.errorRetryA.disabled, false);

    const loadsBeforeA = player.videoA._loadCalls;
    player.errorRetryA.click();
    assert.equal(player.videoA._loadCalls, loadsBeforeA + 1, 'Retry reloads videoA');
    assert.equal(player.videoA.getAttribute('src'), '/view/a.mp4');
    assert.equal(player.errorRetryA.disabled, true);

    player.videoA.dispatchEvent(new CustomEvent('loadedmetadata'));
    assert.equal(player.errorOverlayA.hidden, true, 'loadedmetadata clears videoA error');

    // 2. videoB error -> shows pane B overlay and canplay clears it
    player.videoB.error = { code: 2 };
    player.videoB.dispatchEvent(new CustomEvent('error'));
    assert.equal(player.errorOverlayB.hidden, false);
    assert.match(player.errorTitleB.textContent, /B · Saved/);
    const loadsBeforeB = player.videoB._loadCalls;
    player.errorRetryB.click();
    assert.equal(player.videoB._loadCalls, loadsBeforeB + 1, 'Retry reloads videoB');
    player.videoB.dispatchEvent(new CustomEvent('canplay'));
    assert.equal(player.errorOverlayB.hidden, true, 'canplay clears videoB error');

    // 3. leadVideoA and leadVideoB errors -> show overlays in respective panes and recover via Retry + loadedmetadata/canplay
    player.setLeadIn(true);
    player.leadVideoA.dispatchEvent(new CustomEvent('error'));
    assert.equal(player.errorOverlayA.hidden, false);
    assert.match(player.errorTitleA.textContent, /Lead-in \(Clip 1\)/);
    const loadsBeforeLeadA = player.leadVideoA._loadCalls;
    player.errorRetryA.click();
    assert.equal(player.leadVideoA._loadCalls, loadsBeforeLeadA + 1);
    player.leadVideoA.dispatchEvent(new CustomEvent('loadedmetadata'));
    assert.equal(player.errorOverlayA.hidden, true);

    player.leadVideoB.dispatchEvent(new CustomEvent('error'));
    assert.equal(player.errorOverlayB.hidden, false);
    assert.match(player.errorTitleB.textContent, /Lead-in \(Clip 1\)/);
    const loadsBeforeLeadB = player.leadVideoB._loadCalls;
    player.errorRetryB.click();
    assert.equal(player.leadVideoB._loadCalls, loadsBeforeLeadB + 1);
    player.leadVideoB.dispatchEvent(new CustomEvent('canplay'));
    assert.equal(player.errorOverlayB.hidden, true);

    // 4. destroy() clears listeners so subsequent error events do not re-open overlays
    player.destroy();
    assert.equal(player._listeners.length, 0);
    player.videoA.dispatchEvent(new CustomEvent('error'));
    player.videoB.dispatchEvent(new CustomEvent('error'));
    player.leadVideoA.dispatchEvent(new CustomEvent('error'));
    player.leadVideoB.dispatchEvent(new CustomEvent('error'));
    assert.equal(player.errorOverlayA.hidden, true);
    assert.equal(player.errorOverlayB.hidden, true);
  } finally {
    media.restore();
  }
});

test('ComparePlayer error overlays handle phase transitions, candidate switching, async error races, failed retries, and stage-click guards', () => {
  const media = makeMediaDom();
  try {
    const candidates = [
      { key: 'a', label: 'Active', url: '/view/a.mp4', isActive: true, usable: true },
      { key: 'b', label: 'Take 2', url: '/view/b.mp4', isActive: false, usable: true },
      { key: 'c', label: 'Take 3', url: '/view/c.mp4', isActive: false, usable: true },
    ];
    const player = new ComparePlayer({
      srcA: '/view/a.mp4',
      srcB: '/view/b.mp4',
      labelA: 'A · Active',
      labelB: 'B · Take 2',
      candidates,
      indexA: 0,
      indexB: 1,
      leadIn: { available: true, clipNumber: 1, url: '/view/lead.mp4', startSec: 0, endSec: 1.5, durationSec: 1.5, fps: 24 },
      leadInEnabled: true,
    });

    // 1. Lead-in error shows during lead-in phase, but hides when scrubbing past the cut into Take phase
    assert.equal(player.inLeadInPhase, true);
    player.leadVideoA.dispatchEvent(new CustomEvent('error'));
    player.leadVideoB.dispatchEvent(new CustomEvent('error'));
    assert.equal(player.errorOverlayA.hidden, false);
    assert.equal(player.errorOverlayA.dataset.errorMedia, 'leadVideoA');
    assert.equal(player.errorOverlayB.hidden, false);
    assert.equal(player.errorOverlayB.dataset.errorMedia, 'leadVideoB');

    // Scrub past the 1.5s seam into Take phase -> healthy Take A/B videos must not be obscured
    player.seekVirtual(2.0);
    assert.equal(player.inLeadInPhase, false);
    assert.equal(player.errorOverlayA.hidden, true, 'leadVideoA error hidden outside lead-in phase');
    assert.equal(player.errorOverlayB.hidden, true, 'leadVideoB error hidden outside lead-in phase');

    // Scrubbing back into lead-in phase restores the lead-in error overlay; setLeadIn(false) clears it
    player.seekVirtual(0.5);
    assert.equal(player.inLeadInPhase, true);
    assert.equal(player.errorOverlayA.hidden, false);
    player.setLeadIn(false);
    assert.equal(player.errorOverlayA.hidden, true, 'setLeadIn(false) hides lead-in error overlay');
    assert.equal(player.errorOverlayB.hidden, true);

    // Async error event arriving on unloaded leadVideoA after setLeadIn(false) must be ignored
    assert.equal(player.leadVideoA.getAttribute('src'), null);
    player.leadVideoA.dispatchEvent(new CustomEvent('error'));
    assert.equal(player.errorOverlayA.hidden, true, 'async error on unloaded leadVideoA ignored');

    // 2. Failed retry re-enables the Retry button and restores its label
    player.videoA.error = { code: 2 };
    player.videoA.dispatchEvent(new CustomEvent('error'));
    assert.equal(player.errorOverlayA.hidden, false);
    assert.equal(player.errorRetryA.disabled, false);
    assert.equal(player.errorRetryA.textContent, 'Retry');

    player.errorRetryA.click();
    assert.equal(player.errorRetryA.disabled, true);
    assert.equal(player.errorRetryA.textContent, 'Retrying…');

    // Retry fails with another error event -> button re-enables
    player.videoA.error = { code: 3 };
    player.videoA.dispatchEvent(new CustomEvent('error'));
    assert.equal(player.errorOverlayA.hidden, false);
    assert.equal(player.errorRetryA.disabled, false, 'failed retry re-enables Retry button');
    assert.equal(player.errorRetryA.textContent, 'Retry');

    // 3. Stage-click suppression on overlay / Retry click in wipe and flip modes
    player.stage.getBoundingClientRect = () => ({ left: 0, width: 200, top: 0, height: 100 });
    player.setLayout('wipe');
    player.setWipe(50);
    const overlayStageClick = new CustomEvent('click', { bubbles: true });
    overlayStageClick.button = 0;
    overlayStageClick.clientX = 160;
    Object.defineProperty(overlayStageClick, 'target', { value: player.errorOverlayA });
    player.stage.dispatchEvent(overlayStageClick);
    assert.equal(player.wipe, 50, 'stage click on error overlay must not move wipe');

    const retryStageClick = new CustomEvent('click', { bubbles: true });
    retryStageClick.button = 0;
    retryStageClick.clientX = 160;
    Object.defineProperty(retryStageClick, 'target', { value: player.errorRetryA });
    player.stage.dispatchEvent(retryStageClick);
    assert.equal(player.wipe, 50, 'stage click on Retry button must not move wipe');

    player.setLayout('flip');
    player.setFlipSide('a');
    const flipOverlayClick = new CustomEvent('click', { bubbles: true });
    flipOverlayClick.button = 0;
    Object.defineProperty(flipOverlayClick, 'target', { value: player.errorOverlayA });
    player.stage.dispatchEvent(flipOverlayClick);
    assert.equal(player.flipSide, 'a', 'stage click on error overlay must not flip A/B');

    const flipRetryClick = new CustomEvent('click', { bubbles: true });
    flipRetryClick.button = 0;
    Object.defineProperty(flipRetryClick, 'target', { value: player.errorRetryA });
    player.stage.dispatchEvent(flipRetryClick);
    assert.equal(player.flipSide, 'a', 'stage click on Retry button must not flip A/B');

    // 4. Candidate switching via updateSources / setTakeA / setTakeB clears stale errors
    player.videoB.error = { code: 4 };
    player.videoB.dispatchEvent(new CustomEvent('error'));
    assert.equal(player.errorOverlayA.hidden, false);
    assert.equal(player.errorOverlayB.hidden, false);

    player.setTakeB(2); // switches B from /view/b.mp4 to /view/c.mp4
    assert.equal(player.errorOverlayB.hidden, true, 'setTakeB clears stale videoB error');
    assert.equal(player.errorOverlayA.hidden, false, 'videoA error unaffected by setTakeB');

    player.setTakeA(1); // switches A from /view/a.mp4 to /view/b.mp4
    assert.equal(player.errorOverlayA.hidden, true, 'setTakeA clears stale videoA error');

    player.videoA.dispatchEvent(new CustomEvent('error'));
    player.videoB.dispatchEvent(new CustomEvent('error'));
    assert.equal(player.errorOverlayA.hidden, false);
    assert.equal(player.errorOverlayB.hidden, false);
    player.updateSources({ srcA: '/view/a-new.mp4', srcB: '/view/b-new.mp4' });
    assert.equal(player.errorOverlayA.hidden, true, 'updateSources clears stale videoA error');
    assert.equal(player.errorOverlayB.hidden, true, 'updateSources clears stale videoB error');

    // 5. Empty url guard in _retryPaneMedia() does not wedge button into Retrying…
    player.videoA.dispatchEvent(new CustomEvent('error'));
    assert.equal(player.errorOverlayA.hidden, false);
    player.videoA.removeAttribute('src');
    player._mediaUrls.videoA = '';
    const loadsBeforeEmptyRetry = player.videoA._loadCalls;
    player._retryPaneMedia('a');
    assert.equal(player.videoA._loadCalls, loadsBeforeEmptyRetry, 'empty url retry does not call load()');
    assert.equal(player.errorRetryA.disabled, false, 'empty url retry does not disable Retry button');
    assert.equal(player.errorRetryA.textContent, 'Retry');

    // 6. release() resets _mediaUrls and ignores async error events fired after src removal
    player.updateSources({ srcA: '/view/a-final.mp4', srcB: '/view/b-final.mp4' });
    player.release();
    assert.equal(player._mediaUrls.videoA, '');
    assert.equal(player._mediaUrls.videoB, '');
    assert.equal(player._mediaUrls.leadVideoA, '');
    assert.equal(player._mediaUrls.leadVideoB, '');
    player.videoA.dispatchEvent(new CustomEvent('error'));
    player.videoB.dispatchEvent(new CustomEvent('error'));
    assert.equal(player.errorOverlayA.hidden, true, 'async error after release() does not show ghost overlay');
    assert.equal(player.errorOverlayB.hidden, true, 'async error after release() does not show ghost overlay');

    player.destroy();
  } finally {
    media.restore();
  }
});

test('ComparePlayer destroy() disconnects ResizeObserver and cancels pending overflow animation frame', () => {
  const media = makeMediaDom();
  const prevRO = globalThis.ResizeObserver;
  const prevRaf = globalThis.requestAnimationFrame;
  const prevCancelRaf = globalThis.cancelAnimationFrame;
  const observed = [];
  const instances = [];
  let disconnected = 0;
  let nextRafId = 41;
  const cancelledRafIds = [];

  globalThis.ResizeObserver = class MockResizeObserver {
    constructor(cb) {
      this.cb = cb;
      this.targets = [];
      this.disconnected = false;
      instances.push(this);
    }
    observe(target) {
      this.targets.push(target);
      observed.push(target);
    }
    disconnect() {
      this.disconnected = true;
      disconnected += 1;
    }
  };
  globalThis.requestAnimationFrame = () => {
    const id = nextRafId;
    nextRafId += 1;
    return id;
  };
  globalThis.cancelAnimationFrame = (id) => {
    cancelledRafIds.push(id);
  };

  try {
    const player = new ComparePlayer({ srcA: '/view/a.mp4', srcB: '/view/b.mp4' });
    assert.ok(observed.includes(player.controlsSecondaryTrack), 'observes controlsSecondaryTrack');
    assert.ok(observed.includes(player.stage), 'observes stage via StageViewportController');
    const pendingRafId = player._overflowRafId;
    assert.equal(typeof pendingRafId, 'number', 'initial mount schedules overflow rAF');
    assert.equal(cancelledRafIds.includes(pendingRafId), false, 'pending rAF not yet cancelled before destroy()');

    player.destroy();
    assert.equal(disconnected, instances.length, 'destroy() calls ResizeObserver.disconnect() on all observers');
    assert.ok(instances.every((obs) => obs.disconnected), 'every ResizeObserver instance is disconnected');
    assert.equal(player._overflowObserver, null);
    assert.equal(cancelledRafIds.at(-1), pendingRafId, 'destroy() calls cancelAnimationFrame() for pending overflow rAF');
    assert.equal(player._overflowRafId, null);
  } finally {
    globalThis.ResizeObserver = prevRO;
    globalThis.requestAnimationFrame = prevRaf;
    globalThis.cancelAnimationFrame = prevCancelRaf;
    media.restore();
  }
});

