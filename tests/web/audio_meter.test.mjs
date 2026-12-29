import test from 'node:test';
import assert from 'node:assert/strict';
import {findAll, installDom} from './fake_dom.mjs';
import {
  SequencePlayer,
  METER_FLOOR_DB,
  METER_CEIL_DB,
  linearToDbfs,
  computeChannelLevel,
  createSilentAudioLevel,
} from '../../web/h3c_sequence_player.mjs';
import {StageTransport, dbToMeterPercent, formatMeterDb} from '../../web/h3c_transport.mjs';
import {Studio} from '../../web/h3c_studio.mjs';

installDom();
globalThis.matchMedia ??= () => ({matches: false, addEventListener() {}, removeEventListener() {}});
globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
globalThis.innerWidth ??= 1280;
globalThis.innerHeight ??= 800;
globalThis.window ??= {addEventListener() {}, removeEventListener() {}, matchMedia: globalThis.matchMedia, innerWidth: 1280, innerHeight: 800};
document.addEventListener ??= () => {};
document.removeEventListener ??= () => {};

const baseCreateElement = document.createElement;
document.createElement = (tag) => {
  const node = baseCreateElement(tag);
  node.style.setProperty ??= (k, v) => { node.style[k] = v; };
  node.style.removeProperty ??= (k) => { delete node.style[k]; };
  node.focus ??= () => { document.activeElement = node; };
  node.matches = (selector) => selector.startsWith('.') ? node.classList.contains(selector.slice(1)) : tag === selector;
  node.querySelectorAll = (selector) => findAll(node, (child) => child !== node && Boolean(child.matches?.(selector)));
  node.querySelector = (selector) => node.querySelectorAll(selector)[0] ?? null;
  if (tag === 'video' || tag === 'audio') {
    node.currentTime = 0;
    node.readyState = 4;
    node.ended = false;
    node.paused = true;
    node.play = () => { node.paused = false; return Promise.resolve(); };
    node.pause = () => { node.paused = true; };
    node.load = () => {};
  }
  return node;
};

function makeFakePlaylist({withSoundtrack = true} = {}) {
  return {
    key: 'meter-test',
    totalDuration: 4,
    totalBoxes: 1,
    replacesClipAudio: false,
    segments: [{
      kind: 'clip',
      clipNumber: 1,
      url: '/view/clip1.mp4',
      sourceStartSec: 0,
      sourceEndSec: 4,
      outputStartSec: 0,
      outputEndSec: 4,
    }],
    audioTracks: withSoundtrack ? [{
      slot: 'audio4',
      url: '/view/track.wav',
      windows: [{outputStartSec: 0, outputEndSec: 4, sourceStartSec: 0}],
      gainDb: 0,
      fadeInSec: 0,
      fadeOutSec: 0,
      muted: false,
      solo: false,
    }] : [],
  };
}

test('linearToDbfs, computeChannelLevel, and meter formatting clamp cleanly to [-60, 0] dBFS', () => {
  assert.equal(linearToDbfs(0), METER_FLOOR_DB);
  assert.equal(linearToDbfs(-0.5), METER_FLOOR_DB);
  assert.equal(linearToDbfs(1e-6), METER_FLOOR_DB);
  assert.equal(linearToDbfs(1.0), METER_CEIL_DB);
  assert.equal(linearToDbfs(2.5), METER_CEIL_DB);
  assert.ok(Math.abs(linearToDbfs(0.5) - (-6.0206)) < 0.01);

  const quiet = computeChannelLevel(new Float32Array([0, 0, 0, 0]));
  assert.equal(quiet.peakDb, METER_FLOOR_DB);
  assert.equal(quiet.rmsDb, METER_FLOOR_DB);
  assert.equal(quiet.clipped, false);

  const half = computeChannelLevel(new Float32Array([0.5, -0.5, 0.5, -0.5]));
  assert.ok(Math.abs(half.peakDb - (-6.0206)) < 0.01);
  assert.ok(Math.abs(half.rmsDb - (-6.0206)) < 0.01);
  assert.equal(half.clipped, false);

  // Isolated full-scale -1.0 / +1.0 PCM sample should NOT false-clip
  const fullScalePcm = computeChannelLevel(new Float32Array([0.2, -1.0, 0.2, 1.0, 0.0]));
  assert.equal(fullScalePcm.peakDb, 0);
  assert.equal(fullScalePcm.clipped, false);

  // Float overshoot (> 1.0) or >= 3 consecutive full-scale samples DOES clip
  const overshoot = computeChannelLevel(new Float32Array([0.2, 1.05, -0.2, 0.0]));
  assert.equal(overshoot.peakDb, 0);
  assert.equal(overshoot.clipped, true);
  assert.ok(overshoot.rmsDb < overshoot.peakDb);

  const sustainedClip = computeChannelLevel(new Float32Array([0.1, 1.0, 1.0, 1.0, 0.1]));
  assert.equal(sustainedClip.clipped, true);

  assert.equal(dbToMeterPercent(-60), 0);
  assert.equal(dbToMeterPercent(-30), 50);
  assert.equal(dbToMeterPercent(0), 100);
  assert.equal(formatMeterDb(-60), '-∞ dB');
  assert.equal(formatMeterDb(-12.34), '-12.3 dB');
  assert.equal(formatMeterDb(0), '0.0 dB');
});

test('SequencePlayer routes video and audio through shared master bus + ChannelSplitter + AnalyserNode and stops idle ticks on pause', () => {
  const prevAudioCtx = globalThis.AudioContext;
  const prevRaf = globalThis.requestAnimationFrame;
  const prevCancelRaf = globalThis.cancelAnimationFrame;

  const rafQueue = new Map();
  let nextRafId = 1;
  globalThis.requestAnimationFrame = (fn) => {
    const id = nextRafId++;
    rafQueue.set(id, fn);
    return id;
  };
  globalThis.cancelAnimationFrame = (id) => {
    rafQueue.delete(id);
  };

  let leftSampleValue = 0.5;
  let rightSampleValue = 0.25;
  const connections = [];
  const createdAnalysers = [];
  let audioCtxConstructed = 0;
  let closed = false;

  class FakeAudioContext {
    constructor() {
      audioCtxConstructed += 1;
      this.destination = {kind: 'destination'};
      this.currentTime = 0;
      this.state = 'running';
    }
    createGain() {
      return {
        kind: 'gain',
        gain: {value: 1, setValueAtTime(v) { this.value = v; }},
        connect(dest) { connections.push(['gain', dest]); },
        disconnect() {},
      };
    }
    createMediaElementSource(el) {
      return {
        kind: 'source',
        el,
        connect(dest) { connections.push([`source:${el.tagName}`, dest]); },
        disconnect() {},
      };
    }
    createChannelSplitter(n) {
      return {
        kind: 'splitter',
        channels: n,
        connect(dest, outIdx) { connections.push([`splitter:${outIdx}`, dest]); },
        disconnect() {},
      };
    }
    createAnalyser() {
      const idx = createdAnalysers.length;
      const node = {
        kind: 'analyser',
        idx,
        fftSize: 1024,
        smoothingTimeConstant: 0,
        getFloatTimeDomainData(buf) {
          const val = idx === 0 ? leftSampleValue : rightSampleValue;
          for (let i = 0; i < buf.length; i += 1) buf[i] = val;
        },
        disconnect() {},
      };
      createdAnalysers.push(node);
      return node;
    }
    close() { closed = true; return Promise.resolve(); }
  }

  globalThis.AudioContext = FakeAudioContext;
  const levels = [];
  try {
    const player = new SequencePlayer(makeFakePlaylist(), {
      onAudioLevel: (lvl) => levels.push(lvl),
    });

    // Lazy init: AudioContext & createMediaElementSource must NOT be created before play()
    assert.equal(audioCtxConstructed, 0);
    assert.equal(createdAnalysers.length, 0);

    // Paused -> silent
    assert.deepEqual(player.readAudioLevel(), createSilentAudioLevel());

    // Start playback -> lazily initializes AudioContext, pre-fader _mixBus, _masterGain, splitter, and analysers
    player.play();
    assert.equal(audioCtxConstructed, 1);
    assert.equal(createdAnalysers.length, 2);
    assert.ok(connections.some(([src]) => src === 'splitter:0'));
    assert.ok(connections.some(([src]) => src === 'splitter:1'));
    assert.ok(connections.some(([src]) => src === 'source:VIDEO'));
    assert.ok(connections.some(([src]) => src === 'source:AUDIO'));
    assert.equal(rafQueue.size, 1);
    const [firstId, firstTick] = [...rafQueue.entries()][0];
    rafQueue.delete(firstId);
    firstTick();

    const last = levels.at(-1);
    assert.equal(last.active, true);
    assert.ok(Math.abs(last.leftPeakDb - (-6.02)) < 0.05);
    assert.ok(Math.abs(last.rightPeakDb - (-12.04)) < 0.05);
    assert.equal(last.clipped, false);

    // Pre-fader metering: lowering monitor volume or muting updates _masterGain without silencing pre-fader meter
    player.volume = 0.2;
    assert.equal(player._masterGain.gain.value, 0.2);
    assert.equal(player.readAudioLevel().active, true);
    player.muted = true;
    assert.equal(player._masterGain.gain.value, 0);
    assert.equal(player.readAudioLevel().active, true);
    player.muted = false;
    assert.equal(player._masterGain.gain.value, 0.2);

    // Hot left channel triggers clip
    leftSampleValue = 1.05;
    const clippedLevel = player.readAudioLevel();
    assert.equal(clippedLevel.leftClip, true);
    assert.equal(clippedLevel.rightClip, false);
    assert.equal(clippedLevel.clipped, true);
    assert.equal(clippedLevel.leftPeakDb, 0);

    // Pausing emits silence and cancels any pending RAF so idle CPU stays zero
    player.pause();
    assert.equal(rafQueue.size, 0);
    assert.equal(levels.at(-1).active, false);
    assert.equal(levels.at(-1).leftPeakDb, METER_FLOOR_DB);

    player.destroy();
    assert.equal(closed, true);
  } finally {
    globalThis.AudioContext = prevAudioCtx;
    globalThis.requestAnimationFrame = prevRaf;
    globalThis.cancelAnimationFrame = prevCancelRaf;
  }
});

test('SequencePlayer cleans up partial Web Audio nodes on init failure and skips cross-origin media without CORS', () => {
  const prevAudioCtx = globalThis.AudioContext;
  const prevLocation = globalThis.location;
  let disconnectedCount = 0;

  class FailingAnalyserAudioContext {
    constructor() {
      this.destination = {kind: 'destination'};
      this.currentTime = 0;
      this.state = 'running';
    }
    createGain() {
      return {
        gain: {value: 1, setValueAtTime(v) { this.value = v; }},
        connect() {},
        disconnect() { disconnectedCount += 1; },
      };
    }
    createMediaElementSource() {
      return {connect() {}, disconnect() { disconnectedCount += 1; }};
    }
    createChannelSplitter() {
      return {connect() {}, disconnect() { disconnectedCount += 1; }};
    }
    createAnalyser() {
      throw new Error('analyser init failed');
    }
    close() { return Promise.resolve(); }
  }

  try {
    globalThis.AudioContext = FailingAnalyserAudioContext;
    const player = new SequencePlayer(makeFakePlaylist({withSoundtrack: false}));
    player.play();
    // mixBus + masterGain + splitter must all have been disconnected on partial failure
    assert.equal(disconnectedCount, 3);
    assert.equal(player._mixBus, null);
    assert.equal(player._masterGain, null);
    assert.equal(player._splitter, null);
    player.destroy();

    // Cross-origin guard without CORS
    globalThis.location = {origin: 'http://127.0.0.1:8188', href: 'http://127.0.0.1:8188/'};
    let mediaSourcesCreated = 0;
    class TrackingAudioContext {
      constructor() {
        this.destination = {};
        this.currentTime = 0;
        this.state = 'running';
      }
      createGain() { return {gain: {value: 1, setValueAtTime(v) { this.value = v; }}, connect() {}, disconnect() {}}; }
      createChannelSplitter() { return {connect() {}, disconnect() {}}; }
      createAnalyser() { return {fftSize: 1024, getFloatTimeDomainData() {}, disconnect() {}}; }
      createMediaElementSource() { mediaSourcesCreated += 1; return {connect() {}, disconnect() {}}; }
      close() { return Promise.resolve(); }
    }
    globalThis.AudioContext = TrackingAudioContext;
    const crossPlaylist = makeFakePlaylist({withSoundtrack: false});
    crossPlaylist.segments[0].url = 'https://cdn.example.com/clip1.mp4';
    const crossPlayer = new SequencePlayer(crossPlaylist);
    crossPlayer.play();
    assert.equal(mediaSourcesCreated, 0, 'Cross-origin media without CORS must not attach to createMediaElementSource');
    crossPlayer.destroy();

    // Protocol-relative cross-origin URL without CORS must also be rejected
    const protoRelPlaylist = makeFakePlaylist({withSoundtrack: false});
    protoRelPlaylist.segments[0].url = '//cdn.example.com/clip1.mp4';
    const protoRelPlayer = new SequencePlayer(protoRelPlaylist);
    protoRelPlayer.play();
    assert.equal(mediaSourcesCreated, 0, 'Protocol-relative cross-origin media without CORS must not attach to createMediaElementSource');
    protoRelPlayer.destroy();
  } finally {
    globalThis.AudioContext = prevAudioCtx;
    if (prevLocation === undefined) delete globalThis.location;
    else globalThis.location = prevLocation;
  }
});

test('SequencePlayer degrades gracefully when AudioContext or AnalyserNode is unavailable', () => {
  const prevAudioCtx = globalThis.AudioContext;
  const prevWebkit = globalThis.webkitAudioContext;
  try {
    globalThis.AudioContext = undefined;
    globalThis.webkitAudioContext = undefined;
    const player = new SequencePlayer(makeFakePlaylist());
    assert.deepEqual(player.readAudioLevel(), createSilentAudioLevel());
    player.play();
    assert.equal(player.paused, false);
    player.pause();
    player.destroy();
  } finally {
    globalThis.AudioContext = prevAudioCtx;
    globalThis.webkitAudioContext = prevWebkit;
  }
});

test('StageTransport stereo meter updates L/R peak, RMS, hold, and latches/resets clip badge', () => {
  const tr = new StageTransport({fps: 24});
  assert.ok(tr.audioMeterEl);
  assert.equal(tr.audioMeterReadoutEl.textContent, '-∞ dB');
  assert.equal(tr.audioMeterClipButton.dataset.clipped, 'false');

  tr.updateAudioLevel({
    leftPeakDb: -12,
    rightPeakDb: -24,
    leftRmsDb: -18,
    rightRmsDb: -30,
    leftClip: false,
    rightClip: false,
    clipped: false,
    active: true,
  });
  assert.equal(tr.audioMeterLeft.peakBar.style.width, '80.0%');
  assert.equal(tr.audioMeterLeft.rmsBar.style.width, '70.0%');
  assert.equal(tr.audioMeterRight.peakBar.style.width, '60.0%');
  assert.equal(tr.audioMeterRight.rmsBar.style.width, '50.0%');
  assert.equal(tr.audioMeterLeft.hold.hidden, false);
  assert.equal(tr.audioMeterReadoutEl.textContent, '-12.0 dB');
  assert.equal(tr.audioMeterClipButton.dataset.clipped, 'false');

  // 0.0 dBFS without clip flag must NOT false-latch CLIP
  tr.updateAudioLevel({
    leftPeakDb: 0,
    rightPeakDb: -6,
    leftRmsDb: -6,
    rightRmsDb: -12,
    leftClip: false,
    rightClip: false,
    clipped: false,
    active: true,
  });
  assert.equal(tr.audioMeterClipButton.dataset.clipped, 'false');

  // Explicit clip flag latches clip indicator
  tr.updateAudioLevel({
    leftPeakDb: 0,
    rightPeakDb: -6,
    leftRmsDb: -3,
    rightRmsDb: -10,
    leftClip: true,
    rightClip: false,
    clipped: true,
    active: true,
  });
  assert.equal(tr.audioMeterClipButton.dataset.clipped, 'true');
  assert.equal(tr.audioMeterClipButton.classList.contains('is-clipped'), true);
  assert.equal(tr.audioMeterClipButton.getAttribute('aria-pressed'), 'true');

  // Pausing resets bars to 0% / -∞ dB while keeping clip latched
  tr.updateAudioLevel(null);
  assert.equal(tr.audioMeterLeft.peakBar.style.width, '0.0%');
  assert.equal(tr.audioMeterRight.peakBar.style.width, '0.0%');
  assert.equal(tr.audioMeterReadoutEl.textContent, '-∞ dB');
  assert.equal(tr.audioMeterClipButton.dataset.clipped, 'true');

  // Clicking clip badge clears latch
  tr.audioMeterClipButton.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
  assert.equal(tr.audioMeterClipButton.dataset.clipped, 'false');
  assert.equal(tr.audioMeterClipButton.classList.contains('is-clipped'), false);
  assert.equal(tr.audioMeterClipButton.getAttribute('aria-pressed'), 'false');

  // setAudioMeterAvailable hides meter when outside SequencePlayer
  tr.setAudioMeterAvailable(false);
  assert.equal(tr.audioMeterGroup.hidden, true);
  tr.setAudioMeterAvailable(true);
  assert.equal(tr.audioMeterGroup.hidden, false);
});

test('openExportDialog includes loudness preset selector, forwards it on export, and renders measured LUFS summary', async () => {
  const studio = Object.create(Studio.prototype);
  for (const name of ['screen', 'badge', 'hint', 'exportDialogButton']) {
    studio[name] = document.createElement('div');
  }
  studio.root = document.createElement('div');
  studio.root.hidden = false;
  studio.mobileMedia = {matches: false};

  const calls = {buildVideo: [], exportStems: []};
  studio.host = {
    editor: {
      selected: 0,
      state: {version: 1, boxes: [{id: 'a', frames: 24}]},
      status: {ok: true, delivery_capabilities: null},
      host: {projectAttached: false},
    },
    viewUrl: (file) => `/view/${file.filename}`,
    buildVideo: (quality, options) => {
      calls.buildVideo.push({quality, options});
      return Promise.resolve({
        ok: true,
        delivery_video: {
          building: false,
          file: {filename: 'demo_loud.mp4', subfolder: 'h3_sequences/demo', type: 'output'},
          loudness: {
            preset: 'streaming_14',
            target_lufs: -14.0,
            input_lufs: -22.5,
            output_lufs: -14.0,
            gain_db: 8.5,
            peak_dbfs: -1.1,
            applied: true,
          },
        },
      });
    },
    exportStems: (options) => {
      calls.exportStems.push(options);
      return Promise.resolve({
        ok: true,
        format: options.stem_format,
        stems: [{role: 'mix', file: 'demo_stem_mix.wav', view: {filename: 'demo_stem_mix.wav'}}],
        loudness: {
          preset: 'broadcast_24',
          target_lufs: -24.0,
          input_lufs: null,
          output_lufs: null,
          gain_db: 0.0,
          applied: false,
          skipped_reason: 'below_gate',
        },
      });
    },
  };

  const dialog = studio.openExportDialog();
  const loudnessSel = findAll(dialog, (n) => n.getAttribute?.('data-export-field') === 'loudness_preset')[0];
  assert.ok(loudnessSel);
  assert.equal(loudnessSel.value, 'off');
  const values = findAll(loudnessSel, (n) => n.tagName === 'OPTION').map((o) => o.value);
  assert.deepEqual(values, ['off', 'streaming_14', 'podcast_16', 'broadcast_24']);

  const click = (btn) => btn.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
  const exportVideoBtn = findAll(dialog, (n) => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  const exportStemsBtn = findAll(dialog, (n) => n.tagName === 'BUTTON' && n.textContent === 'Export stems only')[0];
  const resultsBox = findAll(dialog, (n) => n.classList?.contains('h3cx-export-results'))[0];

  loudnessSel.value = 'streaming_14';
  click(exportVideoBtn);
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(calls.buildVideo[0].options.loudness_preset, 'streaming_14');
  assert.match(resultsBox.textContent, /-14\.0 LUFS/);
  assert.match(resultsBox.textContent, /input -22\.5 LUFS/);

  loudnessSel.value = 'broadcast_24';
  click(exportStemsBtn);
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(calls.exportStems[0].loudness_preset, 'broadcast_24');
  assert.match(resultsBox.textContent, /-24\.0 LUFS skipped/);

  studio.closeExportDialog();
});
