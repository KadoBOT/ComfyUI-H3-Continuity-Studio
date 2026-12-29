import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom, findAll} from './fake_dom.mjs';

installDom();

const baseCreateElement = document.createElement;
function enhanceDom() {
  document.createElement = (tag) => {
    const node = baseCreateElement(tag);
    node.matches = (selector) => {
      if (selector === 'video') return node.tagName === 'VIDEO';
      if (selector === 'audio') return node.tagName === 'AUDIO';
      if (selector.startsWith('.')) return node.classList.contains(selector.slice(1));
      if (selector.startsWith('[data-mix-input=')) {
        const key = selector.slice(17, -2);
        return node.dataset?.mixInput === key;
      }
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
      node.readyState = 2;
      node.playsInline = false;
      node.controls = false;
      node.preload = '';
      Object.defineProperty(node, 'src', {
        configurable: true,
        get() { return this.getAttribute('src') ?? ''; },
        set(val) { this.setAttribute('src', val); },
      });
      node.play = () => { node.paused = false; node.ended = false; return Promise.resolve(); };
      node.pause = () => { node.paused = true; };
      node.load = () => {};
    }
    return node;
  };
}
enhanceDom();

const model = await import('../../web/h3c_timeline_model.mjs');
const {AudioLanes} = await import('../../web/h3c_audio_lanes.mjs');
const {
  buildSequencePlaylist,
  SequencePlayer,
  dbToLinear,
  clampFadeDurations,
  isAudioTrackAudible,
  computeTrackMixGain,
} = await import('../../web/h3c_sequence_player.mjs');

const all = (node) => [node, ...(node.children ?? []).flatMap(all)];
const viewUrl = (file) => `/view/${file.filename}`;

function makeEditor(audioClips = null) {
  const state = model.parseState(JSON.stringify({
    boxes: [{id: 'b1', frames: 96, exact: true}, {id: 'b2', frames: 96, exact: true, cut: true}],
    audio_clips: audioClips ?? [
      {slot: 'audio4', title: 'Music', file: {type: 'input', filename: 'music.wav'}, start: 0, source_start: 0, duration: 8, source_duration: 20, in_full_video: true},
      {slot: 'audio5', title: 'Voice', file: {type: 'input', filename: 'voice.wav'}, start: 0, source_start: 0, duration: 8, source_duration: 20, in_full_video: true},
    ],
  }));
  let undoSteps = 0;
  let commits = 0;
  let lanes = null;
  const editor = {
    state,
    selected: 0,
    playheadFrame: 0,
    get undoSteps() { return undoSteps; },
    get commits() { return commits; },
    host: {
      connected: () => ({audios: []}),
      context: () => 0,
      viewUrl,
      undoStep() { undoSteps += 1; },
      confirmAudioUnlock: async () => true,
    },
    commit() {
      commits += 1;
      lanes?.renderLanes(800);
      lanes?.renderSettings();
    },
    inspect() {},
    inspectClip() {},
  };
  lanes = new AudioLanes(editor);
  lanes.span = 192;
  lanes.renderLanes(800);
  lanes.renderSettings();
  return {editor, lanes, state};
}

// ============================================================================
// 1. Model schema, feature gating, and fade clamping
// ============================================================================

test('audio-mix-1 feature flag is omitted for defaults and emitted for non-default mix fields', () => {
  const state = model.parseState(JSON.stringify({
    boxes: [{id: 'b1', frames: 96, exact: true}],
    audio_clips: [
      {slot: 'audio4', file: {type: 'input', filename: 'music.wav'}, start: 0, source_start: 0, duration: 8, source_duration: 12},
    ],
  }));
  assert.equal(model.requiredFeatures(state).includes(model.AUDIO_MIX_FEATURE), false);
  assert.equal(model.OWN_FEATURES.includes(model.AUDIO_MIX_FEATURE), true);

  const clip = state.audio_clips[0];
  model.setAudioClipMix(clip, {gain_db: -12});
  assert.equal(clip.gain_db, -12);
  assert.equal(model.requiredFeatures(state).includes(model.AUDIO_MIX_FEATURE), true);

  model.setAudioClipMix(clip, {gain_db: 0});
  assert.equal(clip.gain_db, undefined);
  assert.equal(model.requiredFeatures(state).includes(model.AUDIO_MIX_FEATURE), false);

  model.setAudioClipMix(clip, {fade_in_sec: 1.5, fade_out_sec: 2.0});
  assert.equal(model.requiredFeatures(state).includes(model.AUDIO_MIX_FEATURE), true);

  // Clamping fade_in_sec + fade_out_sec <= duration
  model.setAudioClipMix(clip, {fade_in_sec: 7.0});
  assert.equal(clip.fade_in_sec, 6.0);
  assert.equal(clip.fade_out_sec, 2.0);

  // Trimming clip duration clamps fades proportionally
  const trimmed = model.editAudioClip(clip, 'right', -4.0);
  assert.equal(trimmed.duration, 4.0);
  assert.ok((trimmed.fade_in_sec ?? 0) + (trimmed.fade_out_sec ?? 0) <= trimmed.duration + 1e-6);
});

// ============================================================================
// 2. AudioLanes UI controls: Mute/Solo, Volume Bar, Fade Handles, Inspector
// ============================================================================

test('AudioLanes Mute/Solo buttons toggle state, update lane classes, and commit single undo step', () => {
  const {editor, lanes, state} = makeEditor();
  const musicClip = state.audio_clips[0];
  const voiceClip = state.audio_clips[1];

  const muteBtn = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-mute') && n.dataset.audioSlot === 'audio4');
  const soloBtn = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-solo') && n.dataset.audioSlot === 'audio5');
  assert.ok(muteBtn, 'Mute button rendered on lane');
  assert.ok(soloBtn, 'Solo button rendered on lane');

  muteBtn.fire('click', {stopPropagation() {}});
  assert.equal(musicClip.muted, true);
  assert.equal(editor.commits, 1);
  assert.equal(editor.undoSteps, 2); // before + after = 1 undo step
  const musicLane = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-lane') && n.dataset.audioSlot === 'audio4');
  assert.equal(musicLane.classList.contains('is-muted'), true);

  soloBtn.fire('click', {stopPropagation() {}});
  assert.equal(voiceClip.solo, true);
  assert.equal(editor.commits, 2);
  const musicLaneAfterSolo = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-lane') && n.dataset.audioSlot === 'audio4');
  const voiceLaneAfterSolo = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-lane') && n.dataset.audioSlot === 'audio5');
  assert.equal(musicLaneAfterSolo.classList.contains('is-dimmed'), true);
  assert.equal(voiceLaneAfterSolo.classList.contains('is-dimmed'), false);
  assert.equal(voiceLaneAfterSolo.classList.contains('is-solo'), true);
});

test('AudioLanes volume bar and fade handles support keyboard nudging and synchronized inspector updates', () => {
  const {editor, lanes, state} = makeEditor();
  const clip = state.audio_clips[0];

  const gainBar = all(lanes.lanes).find((n) => n.dataset?.mixHandle === 'gain' && n.dataset.audioSlot === 'audio4');
  const fadeInHandle = all(lanes.lanes).find((n) => n.dataset?.mixHandle === 'fade-in' && n.dataset.audioSlot === 'audio4');
  const fadeOutHandle = all(lanes.lanes).find((n) => n.dataset?.mixHandle === 'fade-out' && n.dataset.audioSlot === 'audio4');
  assert.ok(gainBar && fadeInHandle && fadeOutHandle);
  assert.equal(gainBar.getAttribute('role'), 'slider');
  assert.equal(fadeInHandle.getAttribute('role'), 'slider');
  assert.equal(fadeOutHandle.getAttribute('role'), 'slider');

  // ArrowDown lowers gain by 1 dB, Shift+ArrowDown lowers by 6 dB
  gainBar.dispatchEvent({type: 'keydown', key: 'ArrowDown', shiftKey: true, preventDefault() {}, stopPropagation() {}});
  assert.equal(clip.gain_db, -6);
  assert.equal(editor.commits, 1);

  // Synchronized inspector reflects -6 dB
  const gainInput = all(lanes.settings).find((n) => n.getAttribute('aria-label') === 'Gain (dB)');
  assert.equal(Number(gainInput.value), -6);

  // Fade-in handle ArrowRight (+0.1s) and Shift+ArrowRight (+1.0s)
  const fadeInLive = all(lanes.lanes).find((n) => n.dataset?.mixHandle === 'fade-in' && n.dataset.audioSlot === 'audio4');
  fadeInLive.dispatchEvent({type: 'keydown', key: 'ArrowRight', shiftKey: true, preventDefault() {}, stopPropagation() {}});
  assert.equal(clip.fade_in_sec, 1);
  const fadeInInput = all(lanes.settings).find((n) => n.getAttribute('aria-label') === 'Fade in (s)');
  assert.equal(Number(fadeInInput.value), 1);

  // Fade-out inspector input clamps to duration - fade_in_sec (8 - 1 = 7)
  const fadeOutInput = all(lanes.settings).find((n) => n.getAttribute('aria-label') === 'Fade out (s)');
  fadeOutInput.value = '10';
  fadeOutInput.dispatchEvent({type: 'change'});
  assert.equal(clip.fade_out_sec, 7);
  assert.equal(Number(fadeOutInput.value), 7);
});

test('AudioLanes pointer drag on volume bar and fade handles updates overlay live and commits single undo step', () => {
  const {editor, lanes, state} = makeEditor();
  const clip = state.audio_clips[0];
  const clipEl = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-clip') && n.dataset.audioSlot === 'audio4');
  clipEl.getBoundingClientRect = () => ({left: 0, top: 0, width: 400, height: 42});
  const gainBar = all(clipEl).find((n) => n.dataset?.mixHandle === 'gain');

  gainBar.dispatchEvent({type: 'pointerdown', button: 0, pointerId: 1, clientX: 50, clientY: 12, preventDefault() {}, stopPropagation() {}});
  // Dragging down by 6px out of 42px => -12 dB
  lanes.root.dispatchEvent({type: 'pointermove', pointerId: 1, clientX: 50, clientY: 18, preventDefault() {}});
  const gainInputDuringDrag = all(lanes.settings).find((n) => n.getAttribute('aria-label') === 'Gain (dB)');
  assert.equal(Number(gainInputDuringDrag.value), -12);
  // Overlay curve updated live before commit
  assert.ok(clipEl._mixOverlay.gainCurve.getAttribute('points').includes('42.86'));
  assert.equal(editor.commits, 0, 'does not commit until pointerup');

  lanes.root.dispatchEvent({type: 'pointerup', pointerId: 1, clientX: 50, clientY: 18});
  assert.equal(clip.gain_db, -12);
  assert.equal(editor.commits, 1);
  assert.equal(editor.undoSteps, 2); // exactly one undo step
});

// ============================================================================
// 3. SequencePlayer Web Audio GainNode chain & HTMLAudioElement fallback
// ============================================================================

function makePlaylistWithMix(audioClips) {
  const state = {
    version: 1,
    boxes: [{id: 'b1', frames: 96, exact: true}],
    audio_clips: audioClips,
  };
  const status = {
    ok: true,
    boxes: [{id: 'b1', status: 'done', video: {file: {filename: '00001.mp4'}, frames: 96, fps: 24, width: 640, height: 360}}],
  };
  return buildSequencePlaylist(state, status, viewUrl);
}

test('computeTrackMixGain and isAudioTrackAudible enforce gain, linear fades, mute, and solo', () => {
  const tracks = [
    {slot: 'audio4', spanStartSec: 0, spanEndSec: 4, gainDb: -6, fadeInSec: 1, fadeOutSec: 1, muted: false, solo: false},
    {slot: 'audio5', spanStartSec: 0, spanEndSec: 4, gainDb: 0, fadeInSec: 0, fadeOutSec: 0, muted: false, solo: true},
  ];
  assert.equal(isAudioTrackAudible(tracks[0], tracks), false);
  assert.equal(isAudioTrackAudible(tracks[1], tracks), true);
  assert.equal(computeTrackMixGain(tracks[0], tracks, 2), 0);
  assert.equal(computeTrackMixGain(tracks[1], tracks, 2), 1);

  // Solo + Muted still respects muted
  tracks[1].muted = true;
  assert.equal(isAudioTrackAudible(tracks[1], tracks), false);
  assert.equal(computeTrackMixGain(tracks[1], tracks, 2), 0);

  // Without solo, linear fade-in/fade-out and gain apply
  tracks[1].solo = false;
  const g0 = computeTrackMixGain(tracks[0], tracks, 0);
  const gHalfIn = computeTrackMixGain(tracks[0], tracks, 0.5);
  const gMid = computeTrackMixGain(tracks[0], tracks, 2.0);
  const gHalfOut = computeTrackMixGain(tracks[0], tracks, 3.5);
  const gEnd = computeTrackMixGain(tracks[0], tracks, 4.0);
  const expectedBase = dbToLinear(-6);
  assert.ok(Math.abs(g0) < 1e-6);
  assert.ok(Math.abs(gHalfIn - expectedBase * 0.5) < 1e-4);
  assert.ok(Math.abs(gMid - expectedBase) < 1e-4);
  assert.ok(Math.abs(gHalfOut - expectedBase * 0.5) < 1e-4);
  assert.ok(Math.abs(gEnd) < 1e-6);

  // Fade clamping
  const clamped = clampFadeDurations(3, 3, 4);
  assert.equal(clamped.fadeInSec, 2);
  assert.equal(clamped.fadeOutSec, 2);
});

test('SequencePlayer routes audio through Web Audio GainNode chain and updates Mute/Solo without desyncing video', () => {
  const prevAudioCtx = globalThis.AudioContext;
  const createdGains = [];
  class FakeAudioContext {
    constructor() {
      this.currentTime = 0;
      this.state = 'running';
      this.destination = {kind: 'destination'};
      this.closed = false;
    }
    createMediaElementSource(el) {
      return {el, connectedTo: null, connect(dst) { this.connectedTo = dst; }, disconnect() { this.connectedTo = null; }};
    }
    createGain() {
      const node = {
        gain: {
          value: 1,
          setCalls: [],
          setValueAtTime(v, t) { this.value = v; this.setCalls.push([v, t]); },
        },
        connectedTo: null,
        connect(dst) { this.connectedTo = dst; },
        disconnect() { this.connectedTo = null; },
      };
      createdGains.push(node);
      return node;
    }
    close() { this.closed = true; return Promise.resolve(); }
  }
  globalThis.AudioContext = FakeAudioContext;
  try {
    const playlist1 = makePlaylistWithMix([
      {slot: 'audio4', file: {filename: 'music.wav'}, start: 0, source_start: 0, duration: 4, in_full_video: true, gain_db: -12, fade_in_sec: 1, fade_out_sec: 1},
      {slot: 'audio5', file: {filename: 'voice.wav'}, start: 0, source_start: 0, duration: 4, in_full_video: true, gain_db: 6},
    ]);
    const player = new SequencePlayer(playlist1);
    player.seek(2.0);
    const activeVideoBefore = player._activeSlot();
    const videoTimeBefore = activeVideoBefore.currentTime;

    assert.equal(createdGains.length, 2);
    assert.ok(Math.abs(createdGains[0].gain.value - dbToLinear(-12)) < 1e-4);
    // Web Audio supports positive gain (+6 dB > 1.0)
    assert.ok(Math.abs(createdGains[1].gain.value - dbToLinear(6)) < 1e-4);

    // Seek into fade-in midpoint (0.5 s)
    player.seek(0.5);
    assert.ok(Math.abs(createdGains[0].gain.value - dbToLinear(-12) * 0.5) < 1e-4);

    // Toggle Solo on audio5 via updatePlaylist() — updates immediately without resetting video
    player.seek(2.0);
    const playlist2 = makePlaylistWithMix([
      {slot: 'audio4', file: {filename: 'music.wav'}, start: 0, source_start: 0, duration: 4, in_full_video: true, gain_db: -12, fade_in_sec: 1, fade_out_sec: 1},
      {slot: 'audio5', file: {filename: 'voice.wav'}, start: 0, source_start: 0, duration: 4, in_full_video: true, gain_db: 6, solo: true},
    ]);
    player.updatePlaylist(playlist2);
    assert.equal(player._activeSlot(), activeVideoBefore);
    assert.equal(player._activeSlot().currentTime, videoTimeBefore);
    assert.equal(createdGains[0].gain.value, 0, 'non-soloed track silenced immediately');
    assert.ok(Math.abs(createdGains[1].gain.value - dbToLinear(6)) < 1e-4);

    player.destroy();
    assert.equal(player._audioCtx, null);
  } finally {
    globalThis.AudioContext = prevAudioCtx;
  }
});

test('SequencePlayer falls back to HTMLAudioElement attenuation when Web Audio is unavailable', () => {
  const prevAudioCtx = globalThis.AudioContext;
  const prevWebkit = globalThis.webkitAudioContext;
  delete globalThis.AudioContext;
  delete globalThis.webkitAudioContext;
  try {
    const playlist = makePlaylistWithMix([
      {slot: 'audio4', file: {filename: 'music.wav'}, start: 0, source_start: 0, duration: 4, in_full_video: true, gain_db: -12, fade_in_sec: 1},
      {slot: 'audio5', file: {filename: 'voice.wav'}, start: 0, source_start: 0, duration: 4, in_full_video: true, muted: true},
    ]);
    const player = new SequencePlayer(playlist);
    player.seek(2.0);
    const musicEl = player._audioElements.get('audio4');
    const voiceEl = player._audioElements.get('audio5');
    assert.equal(musicEl.muted, false);
    assert.ok(Math.abs(musicEl.volume - dbToLinear(-12)) < 1e-4);
    assert.equal(voiceEl.muted, true);
    assert.equal(voiceEl.volume, 0);

    // Fade-in midpoint at 0.5 s
    player.seek(0.5);
    assert.ok(Math.abs(musicEl.volume - dbToLinear(-12) * 0.5) < 1e-4);
    player.destroy();
  } finally {
    if (prevAudioCtx !== undefined) globalThis.AudioContext = prevAudioCtx;
    if (prevWebkit !== undefined) globalThis.webkitAudioContext = prevWebkit;
  }
});

// ============================================================================
// 4. ExpandedTimeline audio mix parity, sticky rail Mute/Solo & Escape cancel
// ============================================================================

test('ExpandedTimeline renders shared audio mix overlay, sticky rail Mute/Solo, keyboard nudge, drag, Escape cancel, and inspector sync', async () => {
  globalThis.window ??= globalThis;
  const winListeners = new Map();
  const prevWinAdd = globalThis.window.addEventListener;
  const prevWinRemove = globalThis.window.removeEventListener;
  const prevWinDispatch = globalThis.window.dispatchEvent;
  globalThis.window.addEventListener = (type, fn) => {
    if (!winListeners.has(type)) winListeners.set(type, new Set());
    winListeners.get(type).add(fn);
  };
  globalThis.window.removeEventListener = (type, fn) => {
    winListeners.get(type)?.delete(fn);
  };
  globalThis.window.dispatchEvent = (evt) => {
    for (const fn of [...(winListeners.get(evt.type) ?? [])]) fn(evt);
    return true;
  };
  globalThis.innerWidth ??= 1440;
  globalThis.innerHeight ??= 900;
  globalThis.localStorage ??= { getItem: () => null, setItem() {} };
  globalThis.matchMedia ??= () => ({ matches: false, addEventListener() {}, removeEventListener() {} });

  try {
    const { ExpandedTimeline } = await import('../../web/h3c_expanded_timeline.mjs');
    const { editor, lanes, state } = makeEditor();
    editor.audioLanes = lanes;
    lanes.selected = 'audio4';
    lanes.renderSettings();

    let expanded = null;
    const baseCommit = editor.commit.bind(editor);
    editor.commit = () => {
      baseCommit();
      if (expanded?.active) expanded.render();
    };
    editor.host.audioInfo = async () => ({ duration: 20 });

    expanded = new ExpandedTimeline(editor);
    editor.expandedTimeline = expanded;
    expanded.active = true;
    expanded.render();

    // 1) Sticky left rail contains per-lane headers with Mute and Solo buttons
    const railHeads = all(expanded.audioRail).filter((n) => n.classList?.contains('h3cet-audio-lane-head'));
    assert.equal(railHeads.length, 2, 'renders one sticky rail header per audio lane');
    const mute4 = all(expanded.audioRail).find((n) => n.classList?.contains('h3ct-audio-mute') && n.dataset.audioSlot === 'audio4');
    const solo5 = all(expanded.audioRail).find((n) => n.classList?.contains('h3ct-audio-solo') && n.dataset.audioSlot === 'audio5');
    assert.ok(mute4 && solo5, 'Mute and Solo buttons rendered inside sticky audioRail');
    assert.equal(mute4.getAttribute('aria-pressed'), 'false');
    assert.equal(solo5.getAttribute('aria-pressed'), 'false');

    // 2) Audio clips contain shared mix SVG, gain bar, and fade handles
    const clip4El = all(expanded.audioTrack).find((n) => n.classList?.contains('h3cet-audio-clip') && n.dataset.audioSlot === 'audio4');
    assert.ok(clip4El?._mixOverlay?.gainCurve, 'Expanded Timeline clip has shared SVG mix overlay');
    const gainBar = all(clip4El).find((n) => n.dataset?.mixHandle === 'gain');
    const fadeIn = all(clip4El).find((n) => n.dataset?.mixHandle === 'fade-in');
    const fadeOut = all(clip4El).find((n) => n.dataset?.mixHandle === 'fade-out');
    assert.ok(gainBar && fadeIn && fadeOut, 'Expanded Timeline clip renders gain bar and fade handles');
    assert.equal(gainBar.getAttribute('role'), 'slider');
    assert.equal(fadeIn.getAttribute('role'), 'slider');
    assert.equal(fadeOut.getAttribute('role'), 'slider');

    // 3) Clicking Mute/Solo updates state, applies is-muted / is-solo / is-dimmed, and commits single undo step
    const prevKey = expanded._audioStructKey;
    mute4.fire('click', { stopPropagation() {} });
    assert.equal(state.audio_clips[0].muted, true);
    assert.notEqual(expanded._audioStructKey, prevKey, '_audioStructKey updates when muted changes');
    assert.equal(editor.commits, 1);
    assert.equal(editor.undoSteps, 2);
    const lane4AfterMute = all(expanded.audioTrack).find((n) => n.classList?.contains('h3cet-audio-lane') && n.dataset.audioSlot === 'audio4');
    assert.equal(lane4AfterMute.classList.contains('is-muted'), true);

    const solo5Live = all(expanded.audioRail).find((n) => n.classList?.contains('h3ct-audio-solo') && n.dataset.audioSlot === 'audio5');
    solo5Live.fire('click', { stopPropagation() {} });
    assert.equal(state.audio_clips[1].solo, true);
    const lane4AfterSolo = all(expanded.audioTrack).find((n) => n.classList?.contains('h3cet-audio-lane') && n.dataset.audioSlot === 'audio4');
    const lane5AfterSolo = all(expanded.audioTrack).find((n) => n.classList?.contains('h3cet-audio-lane') && n.dataset.audioSlot === 'audio5');
    assert.equal(lane4AfterSolo.classList.contains('is-dimmed'), true);
    assert.equal(lane5AfterSolo.classList.contains('is-solo'), true);
    assert.equal(lane5AfterSolo.classList.contains('is-dimmed'), false);

    // 4) Keyboard nudging on gain bar & fade-in updates state, redraws, and syncs inspector
    const gainBarLive = all(expanded.audioTrack).find((n) => n.dataset?.mixHandle === 'gain' && n.dataset.audioSlot === 'audio4');
    gainBarLive.dispatchEvent({ type: 'keydown', key: 'ArrowDown', shiftKey: true, preventDefault() {}, stopPropagation() {} });
    assert.equal(state.audio_clips[0].gain_db, -6);
    const gainInput = all(lanes.settings).find((n) => n.getAttribute('aria-label') === 'Gain (dB)');
    assert.equal(Number(gainInput.value), -6);

    const fadeInLive = all(expanded.audioTrack).find((n) => n.dataset?.mixHandle === 'fade-in' && n.dataset.audioSlot === 'audio4');
    fadeInLive.dispatchEvent({ type: 'keydown', key: 'ArrowRight', shiftKey: true, preventDefault() {}, stopPropagation() {} });
    assert.equal(state.audio_clips[0].fade_in_sec, 1);
    const fadeInInput = all(lanes.settings).find((n) => n.getAttribute('aria-label') === 'Fade in (s)');
    assert.equal(Number(fadeInInput.value), 1);

    // 5) Pointer drag updates live, Escape cancels without committing, pointerup commits single undo step
    const clip4Live = all(expanded.audioTrack).find((n) => n.classList?.contains('h3cet-audio-clip') && n.dataset.audioSlot === 'audio4');
    clip4Live.getBoundingClientRect = () => ({ left: 0, top: 0, width: 400, height: 42 });
    const gainBarForDrag = all(clip4Live).find((n) => n.dataset?.mixHandle === 'gain');
    const commitsBeforeDrag = editor.commits;
    const undoBeforeDrag = editor.undoSteps;

    // Escape cancel test
    gainBarForDrag.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 11, clientX: 60, clientY: 12, preventDefault() {}, stopPropagation() {} });
    globalThis.window.dispatchEvent({ type: 'pointermove', pointerId: 11, clientX: 60, clientY: 18, preventDefault() {} });
    assert.equal(Number(all(lanes.settings).find((n) => n.getAttribute('aria-label') === 'Gain (dB)').value), -18);
    globalThis.window.dispatchEvent({ type: 'keydown', key: 'Escape', preventDefault() {}, stopPropagation() {} });
    assert.equal(state.audio_clips[0].gain_db, -6, 'Escape restores original gain_db');
    assert.equal(Number(all(lanes.settings).find((n) => n.getAttribute('aria-label') === 'Gain (dB)').value), -6);
    assert.equal(editor.commits, commitsBeforeDrag, 'Escape does not commit');

    // Commit drag test
    gainBarForDrag.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 12, clientX: 60, clientY: 12, preventDefault() {}, stopPropagation() {} });
    globalThis.window.dispatchEvent({ type: 'pointermove', pointerId: 12, clientX: 60, clientY: 18, preventDefault() {} });
    globalThis.window.dispatchEvent({ type: 'pointerup', pointerId: 12, clientX: 60, clientY: 18 });
    assert.equal(state.audio_clips[0].gain_db, -18);
    assert.equal(editor.commits, commitsBeforeDrag + 1);
    assert.equal(editor.undoSteps, undoBeforeDrag + 2);

    expanded.destroy();
  } finally {
    globalThis.window.addEventListener = prevWinAdd;
    globalThis.window.removeEventListener = prevWinRemove;
    globalThis.window.dispatchEvent = prevWinDispatch;
  }
});
