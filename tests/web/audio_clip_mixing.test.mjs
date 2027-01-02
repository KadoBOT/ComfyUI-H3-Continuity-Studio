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
      if (selector.startsWith('[data-handle-key=')) {
        const key = selector.slice(18, -2);
        return node.dataset?.handleKey === key;
      }
      return node.tagName === selector.toUpperCase();
    };
    node.querySelectorAll = (selector) => findAll(node, (n) => n !== node && n.matches?.(selector));
    node.querySelector = (selector) => node.querySelectorAll(selector)[0] ?? null;
    if (typeof node.focus !== 'function') {
      node.focus = () => { document.activeElement = node; };
    }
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
const {addAudioClipKeyframe, addAudioClipKeyframeAtPlayhead, resolveAudioKeyframeLocalSec} = await import('../../web/h3c_audio_mix_overlay.mjs');
const {ExpandedTimeline, computeExpandedSpans} = await import('../../web/h3c_expanded_timeline.mjs');
const {closeHandleStepper, getActiveHandleStepper} = await import('../../web/h3c_accessible_handle.mjs');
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
  assert.equal(gainBar.getAttribute('aria-orientation'), 'vertical');
  assert.match(gainBar.style.top, /^clamp\(12px,\s*[0-9.]+%,\s*calc\(100% - 12px\)\)$/);
  assert.equal(fadeInHandle.getAttribute('role'), 'slider');
  assert.equal(fadeInHandle.getAttribute('aria-orientation'), 'horizontal');
  assert.equal(fadeOutHandle.getAttribute('role'), 'slider');
  assert.equal(fadeOutHandle.getAttribute('aria-orientation'), 'horizontal');

  // ArrowDown lowers gain by 1 dB, Shift+ArrowDown lowers by 6 dB
  gainBar.dispatchEvent({type: 'keydown', key: 'ArrowDown', shiftKey: true, preventDefault() {}, stopPropagation() {}});
  assert.equal(clip.gain_db, -6);
  assert.equal(editor.commits, 1);
  const gainBarAfter = all(lanes.lanes).find((n) => n.dataset?.mixHandle === 'gain' && n.dataset.audioSlot === 'audio4');
  assert.equal(gainBarAfter.getAttribute('aria-orientation'), 'vertical');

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
    assert.equal(createdGains.length, 0, 'Web Audio initializes lazily on play()');
    player.play();
    player.pause();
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
    assert.equal(gainBar.getAttribute('aria-orientation'), 'vertical');
    assert.match(gainBar.style.top, /^clamp\(12px,\s*[0-9.]+%,\s*calc\(100% - 12px\)\)$/);
    assert.equal(fadeIn.getAttribute('role'), 'slider');
    assert.equal(fadeIn.getAttribute('aria-orientation'), 'horizontal');
    assert.equal(fadeOut.getAttribute('role'), 'slider');
    assert.equal(fadeOut.getAttribute('aria-orientation'), 'horizontal');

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

test('ExpandedTimeline.destroy() aborts an active audio gain drag and removes window listeners', async () => {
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
    editor.host.audioInfo = async () => ({ duration: 20 });

    const expanded = new ExpandedTimeline(editor);
    editor.expandedTimeline = expanded;
    expanded.active = true;
    expanded.render();

    const clip4El = all(expanded.audioTrack).find((n) => n.classList?.contains('h3cet-audio-clip') && n.dataset.audioSlot === 'audio4');
    clip4El.getBoundingClientRect = () => ({ left: 0, top: 0, width: 400, height: 42 });
    const gainBar = all(clip4El).find((n) => n.dataset?.mixHandle === 'gain');

    const pointerMoveBefore = winListeners.get('pointermove')?.size ?? 0;
    const pointerUpBefore = winListeners.get('pointerup')?.size ?? 0;
    const keydownBefore = winListeners.get('keydown')?.size ?? 0;
    const commitsBefore = editor.commits;

    gainBar.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 31, clientX: 60, clientY: 12, preventDefault() {}, stopPropagation() {} });
    const pointerMoveDuringDrag = winListeners.get('pointermove')?.size ?? 0;
    const pointerUpDuringDrag = winListeners.get('pointerup')?.size ?? 0;
    const keydownDuringDrag = winListeners.get('keydown')?.size ?? 0;
    assert.ok(pointerMoveDuringDrag > pointerMoveBefore, 'drag registers window pointermove listener');
    assert.ok(pointerUpDuringDrag > pointerUpBefore, 'drag registers window pointerup listener');
    assert.ok(keydownDuringDrag > keydownBefore, 'drag registers window keydown listener');

    globalThis.window.dispatchEvent({ type: 'pointermove', pointerId: 31, clientX: 60, clientY: 18, preventDefault() {} });
    assert.equal(Number(all(lanes.settings).find((n) => n.getAttribute('aria-label') === 'Gain (dB)').value), -12);

    // Destroying ExpandedTimeline mid-drag must abort the drag and remove bindPointerDrag's window listeners
    expanded.destroy();
    assert.equal(winListeners.get('pointermove')?.size ?? 0, pointerMoveDuringDrag - 1, 'destroy removes bindPointerDrag pointermove listener');
    assert.equal(winListeners.get('pointerup')?.size ?? 0, pointerUpDuringDrag - 1, 'destroy removes bindPointerDrag pointerup listener');
    assert.equal(winListeners.get('keydown')?.size ?? 0, keydownBefore, 'destroy removes bindPointerDrag keydown listener');
    assert.equal(state.audio_clips[0].gain_db, undefined, 'aborted drag does not mutate committed gain_db');
    assert.equal(Number(all(lanes.settings).find((n) => n.getAttribute('aria-label') === 'Gain (dB)').value), 0, 'destroy restores inspector gain input');
    assert.equal(editor.commits, commitsBefore, 'aborted drag does not commit');

    // Subsequent stray pointermove/pointerup must have no effect on audio mix
    globalThis.window.dispatchEvent({ type: 'pointermove', pointerId: 31, clientX: 60, clientY: 24, preventDefault() {} });
    globalThis.window.dispatchEvent({ type: 'pointerup', pointerId: 31, clientX: 60, clientY: 24 });
    assert.equal(Number(all(lanes.settings).find((n) => n.getAttribute('aria-label') === 'Gain (dB)').value), 0);
    assert.equal(editor.commits, commitsBefore);
  } finally {
    globalThis.window.addEventListener = prevWinAdd;
    globalThis.window.removeEventListener = prevWinRemove;
    globalThis.window.dispatchEvent = prevWinDispatch;
  }
});

test('AudioLanes multi-segment box_windows clips assign unique handle keys and clamp fades consistently across drag and keyboard nudge', () => {
  const { editor, lanes, state } = makeEditor();
  state.boxes = [
    { id: 'b1', frames: 48, exact: true }, // 2.0s
    { id: 'b2', frames: 72, exact: true }, // 3.0s
  ];
  state.audio_clips = [
    {
      slot: 'audio4',
      file: { filename: 'music.wav' },
      title: 'Music',
      start: 0,
      source_start: 0,
      duration: 5,
      source_duration: 10,
      in_full_video: true,
      box_windows: {
        by_box: {
          b1: { offset: 0, source_start: 0, duration: 2 },
          b2: { offset: 0, source_start: 2, duration: 3 },
        },
      },
    },
  ];
  lanes.render(120);

  const gainBars = all(lanes.lanes).filter((n) => n.dataset?.mixHandle === 'gain' && n.dataset.audioSlot === 'audio4');
  const fadeIns = all(lanes.lanes).filter((n) => n.dataset?.mixHandle === 'fade-in' && n.dataset.audioSlot === 'audio4');
  assert.equal(gainBars.length, 2, 'renders one gain bar per box_windows segment');
  assert.notEqual(gainBars[0].dataset.handleKey, gainBars[1].dataset.handleKey, 'segment gain handles have unique handle keys');
  assert.notEqual(fadeIns[0].dataset.handleKey, fadeIns[1].dataset.handleKey, 'segment fade-in handles have unique handle keys');

  // Segment 0 has duration 2.0s while recording.duration is 5.0s: keyboard End clamps to segment duration (2.0s), matching drag
  assert.equal(fadeIns[0].getAttribute('aria-valuemax'), '20', 'segment 0 fade-in slider max matches 2.0s segment duration');
  fadeIns[0].dispatchEvent({ type: 'keydown', key: 'End', preventDefault() {}, stopPropagation() {} });
  assert.equal(state.audio_clips[0].fade_in_sec, 2, 'keyboard nudge clamps fade_in_sec to 2.0s segment duration');
});

test('AudioLanes and TrackEditor restore @slot label when reverting from multi-track mode to classic mode', async () => {
  const { TrackEditor } = await import('../../web/h3c_track_editor.mjs');
  const { editor, lanes, state } = makeEditor();
  editor.audioLanes = lanes;
  editor.laneEl = document.createElement('div');
  editor.connectedSets = () => ({});
  editor.describe = () => ({});
  editor.box = () => state.boxes[0];
  editor.inspectClip = () => {};
  const trackEditor = new TrackEditor(editor);

  // Enable independent tracks mode and decorate audio lane header
  state.tracks = [
    { id: 'v1', type: 'video', name: 'Video 1' },
    { id: 'a1', type: 'audio', name: 'Audio 1' },
  ];
  state.audio_clips[0].track = 'a1';
  lanes.render(240);
  trackEditor.decorateAudio();
  const laneInMulti = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-lane') && n.dataset.audioSlot === 'audio4');
  assert.ok(all(laneInMulti._audioHeadTop).some((n) => n.classList?.contains('h3ct-lane-header')), 'multi-track places lane header inside _audioHeadTop');

  // Revert to classic mode (e.g. via Undo) without changing clip objects
  delete state.tracks;
  lanes.render(240);
  trackEditor.decorateAudio();
  const laneInClassic = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-lane') && n.dataset.audioSlot === 'audio4');
  const slotLabel = all(laneInClassic._audioHeadTop).find((n) => n.classList?.contains('h3ct-audio-lane-slot'));
  assert.ok(slotLabel, '@slot label is restored in _audioHeadTop after reverting to classic mode');
  assert.equal(slotLabel.textContent, '@audio4');
});

test('SequencePlayer Web Audio GainNode skips redundant writes over 600 steady ticks and updates smoothly during fades', () => {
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
    const steadyPl = makePlaylistWithMix([
      {slot: 'audio4', file: {filename: 'music.wav'}, start: 0, source_start: 0, duration: 4, in_full_video: true, gain_db: -6},
      {slot: 'audio5', file: {filename: 'voice.wav'}, start: 0, source_start: 0, duration: 4, in_full_video: true, gain_db: 3},
    ]);
    const player = new SequencePlayer(steadyPl);
    player.play();
    assert.equal(createdGains.length, 2);

    // Clear initial setup calls and run 600 steady-state _syncAudio ticks.
    for (const g of createdGains) g.gain.setCalls.length = 0;
    for (let tick = 0; tick < 600; tick++) {
      player._outputTime = (tick / 600) * 3.9;
      player._syncAudio(false);
    }
    assert.equal(createdGains[0].gain.setCalls.length, 0, 'no redundant GainNode writes on steady track 0');
    assert.equal(createdGains[1].gain.setCalls.length, 0, 'no redundant GainNode writes on steady track 1');

    // Mix changes via volume/muted/updatePlaylist invalidate cache and write immediately.
    player.volume = 0.5;
    assert.ok(createdGains[0].gain.setCalls.length > 0, 'volume change updates GainNode');
    assert.ok(Math.abs(createdGains[0].gain.value - 0.5 * dbToLinear(-6)) < 1e-4);

    // Update playlist to enable fade-in & fade-out on audio4.
    const fadePl = makePlaylistWithMix([
      {slot: 'audio4', file: {filename: 'music.wav'}, start: 0, source_start: 0, duration: 4, in_full_video: true, gain_db: 0, fade_in_sec: 1, fade_out_sec: 1},
      {slot: 'audio5', file: {filename: 'voice.wav'}, start: 0, source_start: 0, duration: 4, in_full_video: true, gain_db: 0},
    ]);
    player.volume = 1;
    player.updatePlaylist(fadePl);
    for (const g of createdGains) g.gain.setCalls.length = 0;

    // Step through fade-in [0..1s]
    for (let i = 1; i <= 10; i++) {
      player._outputTime = i * 0.1;
      player._syncAudio(false);
    }
    assert.ok(createdGains[0].gain.setCalls.length >= 8, 'fade-in updates GainNode smoothly');
    assert.equal(createdGains[1].gain.setCalls.length, 0, 'non-fading track skips redundant GainNode writes even when sibling fades');
    assert.ok(Math.abs(createdGains[0].gain.value - 1) < 1e-4);

    // Flat sustain [1.2..2.8s]: zero GainNode writes
    createdGains[0].gain.setCalls.length = 0;
    for (let i = 0; i < 16; i++) {
      player._outputTime = 1.2 + i * 0.1;
      player._syncAudio(false);
    }
    assert.equal(createdGains[0].gain.setCalls.length, 0, 'flat sustain skips redundant GainNode writes');

    // Fade-out [3..4s] reaches exact 0
    for (let i = 1; i <= 10; i++) {
      player._outputTime = 3.0 + i * 0.1;
      player._syncAudio(false);
    }
    assert.ok(createdGains[0].gain.setCalls.length >= 8, 'fade-out updates GainNode smoothly');
    assert.equal(createdGains[0].gain.value, 0, 'fade-out reaches exact 0');

    player.destroy();
  } finally {
    globalThis.AudioContext = prevAudioCtx;
  }
});

// ============================================================================
// 5. Volume Keyframes: Model, Trimming, Web Audio Ramps & Interactive Overlay
// ============================================================================

test('volume_keyframes model gating, normalization, and trim/duration pruning', () => {
  const state = model.parseState(JSON.stringify({
    boxes: [{id: 'b1', frames: 192, exact: true}],
    audio_clips: [
      {slot: 'audio4', file: {type: 'input', filename: 'music.wav'}, start: 0, source_start: 0, duration: 8, source_duration: 12},
    ],
  }));
  const clip = state.audio_clips[0];
  assert.equal(model.requiredFeatures(state).includes(model.AUDIO_MIX_FEATURE), false);

  // Unsorted and out-of-range inputs are sorted and clamped
  model.setAudioClipMix(clip, {
    volume_keyframes: [
      {t_sec: 5.0, gain_db: -12},
      {t_sec: 1.0, gain_db: 0},
      {t_sec: 9.5, gain_db: 30},
    ],
  });
  assert.deepEqual(clip.volume_keyframes, [
    {t_sec: 1, gain_db: 0},
    {t_sec: 5, gain_db: -12},
    {t_sec: 8, gain_db: 24},
  ]);
  assert.equal(model.requiredFeatures(state).includes(model.AUDIO_MIX_FEATURE), true);

  // Right trim drops out-of-range keyframes past new duration
  const rightTrimmed = model.editAudioClip(clip, 'right', -4.0);
  assert.equal(rightTrimmed.duration, 4.0);
  assert.deepEqual(rightTrimmed.volume_keyframes, [{t_sec: 1, gain_db: 0}]);

  // Left trim shifts clip-local timestamps and drops points before new start
  const leftTrimmed = model.editAudioClip(clip, 'left', 2.0);
  assert.equal(leftTrimmed.duration, 6.0);
  assert.deepEqual(leftTrimmed.volume_keyframes, [
    {t_sec: 3, gain_db: -12},
    {t_sec: 6, gain_db: 24},
  ]);

  // Clearing keyframes omits key and drops audio-mix-1
  model.setAudioClipMix(clip, {volume_keyframes: []});
  assert.equal(clip.volume_keyframes, undefined);
  assert.equal(model.requiredFeatures(state).includes(model.AUDIO_MIX_FEATURE), false);
});

test('SequencePlayer schedules Web Audio linearRampToValueAtTime and cancels on play, pause, seek, and loop wrap', () => {
  const prevAudioCtx = globalThis.AudioContext;
  const createdGains = [];
  class FakeAudioContext {
    constructor() {
      this.currentTime = 10;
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
          cancelCalls: [],
          rampCalls: [],
          cancelScheduledValues(t) { this.cancelCalls.push(t); },
          setValueAtTime(v, t) { this.value = v; this.setCalls.push([v, t]); },
          linearRampToValueAtTime(v, t) { this.rampCalls.push([v, t]); },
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
    const kfs = [
      {t_sec: 0.5, gain_db: 0},
      {t_sec: 1.5, gain_db: -12},
      {t_sec: 2.5, gain_db: -12},
      {t_sec: 3.5, gain_db: 0},
    ];
    const playlist = makePlaylistWithMix([
      {slot: 'audio4', file: {filename: 'music.wav'}, start: 0, source_start: 0, duration: 4, in_full_video: true, volume_keyframes: kfs},
    ]);
    const track = playlist.audioTracks[0];
    const gDuck = dbToLinear(-12);
    // Piecewise-linear evaluation matches delivery.apply_clip_mix_envelope
    assert.ok(Math.abs(computeTrackMixGain(track, playlist.audioTracks, 0.25) - 1.0) < 1e-5);
    assert.ok(Math.abs(computeTrackMixGain(track, playlist.audioTracks, 1.0) - 0.5 * (1.0 + gDuck)) < 1e-4);
    assert.ok(Math.abs(computeTrackMixGain(track, playlist.audioTracks, 2.0) - gDuck) < 1e-4);
    assert.ok(Math.abs(computeTrackMixGain(track, playlist.audioTracks, 3.0) - 0.5 * (1.0 + gDuck)) < 1e-4);

    const player = new SequencePlayer(playlist, {loop: true});
    player.play();
    assert.equal(createdGains.length, 1);
    const g = createdGains[0].gain;
    assert.ok(g.cancelCalls.length >= 1, 'cancels previous scheduled values on play');
    assert.ok(g.rampCalls.length >= 4, 'schedules linearRampToValueAtTime breakpoints on play');
    // Verify the -12 dB target appears at ctxTime = 10 + 1.5 = 11.5
    const duckRamp = g.rampCalls.find(([, t]) => Math.abs(t - 11.5) < 1e-3);
    assert.ok(duckRamp, 'schedules ramp at t=1.5s');
    assert.ok(Math.abs(duckRamp[0] - gDuck) < 1e-4);

    // Seek mid-clip cancels and reschedules remaining ramps only
    const cancelsBeforeSeek = g.cancelCalls.length;
    g.rampCalls.length = 0;
    player.seek(2.0);
    assert.ok(g.cancelCalls.length > cancelsBeforeSeek, 'cancels scheduled values on seek');
    assert.ok(Math.abs(g.value - gDuck) < 1e-4, 'anchors gain at seek position');
    assert.ok(g.rampCalls.some(([, t]) => Math.abs(t - 11.5) < 1e-3), 'reschedules future ramp at 2.0 -> 3.5 (+1.5s)');

    // Pause cancels scheduled future ramps without scheduling new ones
    const cancelsBeforePause = g.cancelCalls.length;
    g.rampCalls.length = 0;
    player.pause();
    assert.ok(g.cancelCalls.length > cancelsBeforePause, 'cancels scheduled ramps on pause');
    assert.equal(g.rampCalls.length, 0, 'does not schedule future ramps while paused');

    // Loop wrap back to 0 reschedules full ramp sequence
    player.play();
    g.rampCalls.length = 0;
    const cancelsBeforeLoop = g.cancelCalls.length;
    player._seekInternal(0, {fromRegion: true, emit: false});
    assert.ok(g.cancelCalls.length > cancelsBeforeLoop, 'cancels ramps on loop wrap');
    assert.ok(g.rampCalls.length >= 4, 'reschedules ramps from 0 on loop wrap');

    player.destroy();
  } finally {
    globalThis.AudioContext = prevAudioCtx;
  }
});

test('AudioLanes volume keyframes support Alt-click add, 2D drag, Escape cancel, keyboard nudge, Delete/dblclick removal, and inspector clear', () => {
  const {editor, lanes, state} = makeEditor();
  const clip = state.audio_clips[0];
  const clipEl = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-clip') && n.dataset.audioSlot === 'audio4');
  clipEl.getBoundingClientRect = () => ({left: 0, top: 0, width: 400, height: 42});

  // 1) Alt-click on clip adds keyframe at t=2.0s (x=100/400 * 8s), gain=-12 dB (y=18/42 -> 42.86% -> -12 dB)
  clipEl.dispatchEvent({
    type: 'pointerdown',
    button: 0,
    altKey: true,
    clientX: 100,
    clientY: 18,
    target: clipEl,
    preventDefault() {},
    stopPropagation() {},
  });
  assert.equal(clip.volume_keyframes.length, 1);
  assert.equal(clip.volume_keyframes[0].t_sec, 2);
  assert.equal(clip.volume_keyframes[0].gain_db, -12);
  assert.equal(editor.commits, 1);
  assert.equal(editor.undoSteps, 2);

  // Rendered keyframe node + multi-point SVG gain curve
  const clipElAfterAdd = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-clip') && n.dataset.audioSlot === 'audio4');
  clipElAfterAdd.getBoundingClientRect = () => ({left: 0, top: 0, width: 400, height: 42});
  const kfNodes = all(clipElAfterAdd).filter((n) => n.dataset?.mixHandle === 'keyframe');
  assert.equal(kfNodes.length, 1);
  assert.equal(kfNodes[0].getAttribute('role'), 'slider');
  assert.equal(kfNodes[0].getAttribute('aria-orientation'), 'vertical');
  assert.equal(clipElAfterAdd._mixOverlay.gainBar.dataset.hasKeyframes, '1');

  // 2) Keyboard nudge on keyframe node (Shift+ArrowDown -> -6 dB => -18 dB)
  kfNodes[0].dispatchEvent({type: 'keydown', key: 'ArrowDown', shiftKey: true, preventDefault() {}, stopPropagation() {}});
  assert.equal(clip.volume_keyframes[0].gain_db, -18);
  assert.equal(editor.commits, 2);

  // 3) 2D Pointer drag on keyframe node (dx=+50px -> +1.0s => 3.0s, dy=-3px -> +6 dB => -12 dB)
  const clipElBeforeDrag = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-clip') && n.dataset.audioSlot === 'audio4');
  clipElBeforeDrag.getBoundingClientRect = () => ({left: 0, top: 0, width: 400, height: 42});
  const kfLive = all(clipElBeforeDrag).find((n) => n.dataset?.mixHandle === 'keyframe');
  kfLive.dispatchEvent({type: 'pointerdown', button: 0, pointerId: 7, clientX: 100, clientY: 21, preventDefault() {}, stopPropagation() {}});
  lanes.root.dispatchEvent({type: 'pointermove', pointerId: 7, clientX: 150, clientY: 18, preventDefault() {}});
  assert.equal(editor.commits, 2, 'does not commit until pointerup');
  lanes.root.dispatchEvent({type: 'pointerup', pointerId: 7, clientX: 150, clientY: 18});
  assert.equal(clip.volume_keyframes[0].t_sec, 3);
  assert.equal(clip.volume_keyframes[0].gain_db, -12);
  assert.equal(editor.commits, 3);

  // 3b) Escape during drag cancels without committing and restores curve
  const prevWin = globalThis.window;
  const winListeners = new Map();
  globalThis.window = {
    addEventListener(type, fn) {
      if (!winListeners.has(type)) winListeners.set(type, new Set());
      winListeners.get(type).add(fn);
    },
    removeEventListener(type, fn) { winListeners.get(type)?.delete(fn); },
    dispatchEvent(evt) { for (const fn of [...(winListeners.get(evt.type) ?? [])]) fn(evt); return true; },
  };
  try {
    const clipElForEsc = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-clip') && n.dataset.audioSlot === 'audio4');
    clipElForEsc.getBoundingClientRect = () => ({left: 0, top: 0, width: 400, height: 42});
    const ptsBeforeEsc = clipElForEsc._mixOverlay.gainCurve.getAttribute('points');
    const kfForEsc = all(clipElForEsc).find((n) => n.dataset?.mixHandle === 'keyframe');
    kfForEsc.dispatchEvent({type: 'pointerdown', button: 0, pointerId: 8, clientX: 150, clientY: 18, preventDefault() {}, stopPropagation() {}});
    lanes.root.dispatchEvent({type: 'pointermove', pointerId: 8, clientX: 250, clientY: 5, preventDefault() {}});
    assert.notEqual(clipElForEsc._mixOverlay.gainCurve.getAttribute('points'), ptsBeforeEsc, 'drag updates gain curve live');
    globalThis.window.dispatchEvent({type: 'keydown', key: 'Escape', preventDefault() {}, stopPropagation() {}});
    assert.equal(clip.volume_keyframes[0].t_sec, 3, 'Escape restores original keyframe time');
    assert.equal(clip.volume_keyframes[0].gain_db, -12, 'Escape restores original keyframe gain');
    assert.equal(clipElForEsc._mixOverlay.gainCurve.getAttribute('points'), ptsBeforeEsc, 'Escape restores gain curve SVG');
    assert.equal(editor.commits, 3, 'Escape does not commit');
  } finally {
    globalThis.window = prevWin;
  }

  // 4) Add a second keyframe, click inspector "Clear 2 kf" button, then re-add and test Delete/dblclick removal
  const clipElForSecond = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-clip') && n.dataset.audioSlot === 'audio4');
  clipElForSecond.getBoundingClientRect = () => ({left: 0, top: 0, width: 400, height: 42});
  clipElForSecond.dispatchEvent({
    type: 'pointerdown',
    button: 0,
    altKey: true,
    clientX: 300,
    clientY: 12,
    target: clipElForSecond,
    preventDefault() {},
    stopPropagation() {},
  });
  assert.equal(clip.volume_keyframes.length, 2);

  // Inspector renders "Clear 2 kf" button and clicking it clears all keyframes
  const clearBtn = all(lanes.settings).find((n) => n.getAttribute?.('aria-label') === 'Clear 2 volume keyframes');
  assert.ok(clearBtn, 'inspector renders clear keyframes button');
  clearBtn.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
  assert.equal(clip.volume_keyframes, undefined, 'clicking Clear button removes all keyframes');
  assert.equal(editor.commits, 5);

  // Re-add two keyframes to verify Delete key, dblclick, and read-only gating
  model.setAudioClipMix(clip, {volume_keyframes: [{t_sec: 2, gain_db: -6}, {t_sec: 6, gain_db: -12}]});
  lanes.renderLanes(800);
  lanes.renderSettings();

  // Read-only gating blocks Alt-click add, drag, keyboard nudge, Delete, dblclick, and Clear
  editor.readOnly = ['future-feature'];
  lanes.renderLanes(800);
  lanes.renderSettings();
  const commitsBeforeRo = editor.commits;
  const clipElRo = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-clip') && n.dataset.audioSlot === 'audio4');
  clipElRo.getBoundingClientRect = () => ({left: 0, top: 0, width: 400, height: 42});
  clipElRo.dispatchEvent({type: 'pointerdown', button: 0, altKey: true, clientX: 200, clientY: 18, target: clipElRo, preventDefault() {}, stopPropagation() {}});
  const kfRo = all(clipElRo).filter((n) => n.dataset?.mixHandle === 'keyframe');
  kfRo[0].dispatchEvent({type: 'keydown', key: 'ArrowDown', shiftKey: true, preventDefault() {}, stopPropagation() {}});
  kfRo[0].dispatchEvent({type: 'keydown', key: 'Delete', preventDefault() {}, stopPropagation() {}});
  kfRo[0].dispatchEvent({type: 'dblclick', preventDefault() {}, stopPropagation() {}});
  kfRo[0].dispatchEvent({type: 'pointerdown', button: 0, pointerId: 9, clientX: 100, clientY: 18, preventDefault() {}, stopPropagation() {}});
  lanes.root.dispatchEvent({type: 'pointermove', pointerId: 9, clientX: 180, clientY: 10, preventDefault() {}});
  lanes.root.dispatchEvent({type: 'pointerup', pointerId: 9, clientX: 180, clientY: 10});
  const clearBtnRo = all(lanes.settings).find((n) => n.getAttribute?.('aria-label') === 'Clear 2 volume keyframes');
  assert.equal(clearBtnRo?.disabled, true, 'clear button is disabled when read-only');
  assert.equal(clip.volume_keyframes.length, 2, 'read-only blocks all keyframe edits');
  assert.equal(clip.volume_keyframes[0].gain_db, -6);
  assert.equal(editor.commits, commitsBeforeRo);
  editor.readOnly = [];
  lanes.renderLanes(800);
  lanes.renderSettings();

  const kfPair = all(lanes.lanes).filter((n) => n.dataset?.mixHandle === 'keyframe' && n.dataset.audioSlot === 'audio4');
  assert.equal(kfPair.length, 2);
  kfPair[0].dispatchEvent({type: 'keydown', key: 'Delete', preventDefault() {}, stopPropagation() {}});
  assert.equal(clip.volume_keyframes.length, 1);

  const kfLast = all(lanes.lanes).find((n) => n.dataset?.mixHandle === 'keyframe' && n.dataset.audioSlot === 'audio4');
  kfLast.dispatchEvent({type: 'dblclick', preventDefault() {}, stopPropagation() {}});
  assert.equal(clip.volume_keyframes, undefined);
});

test('volume_keyframes 24fps rounding stays <= duration, max cap is enforced, and trim commit deletes omitted keyframes', () => {
  for (const frames of [16, 100]) {
    const dur = frames / model.FPS; // 0.666666... and 4.166666... (4-decimal round would exceed dur + 1e-6)
    const normalized = model.normalizeVolumeKeyframes([{t_sec: dur, gain_db: -6}], dur);
    assert.equal(normalized.length, 1);
    assert.ok(normalized[0].t_sec <= dur, `normalized t_sec (${normalized[0].t_sec}) must not exceed ${dur}`);

    const clip = {slot: 'audio4', start: 0, source_start: 0, duration: dur + 1, source_duration: dur + 4, volume_keyframes: [{t_sec: dur, gain_db: -6}]};
    const trimmed = model.editAudioClip(clip, 'right', -1);
    assert.ok(trimmed.volume_keyframes[0].t_sec <= trimmed.duration, 'editAudioClip t_sec must not exceed trimmed duration');
  }

  // Max keyframe cap (256)
  const many = Array.from({length: model.AUDIO_VOLUME_KEYFRAMES_MAX + 20}, (_, i) => ({t_sec: i * 0.01, gain_db: 0}));
  const capped = model.normalizeVolumeKeyframes(many, 10);
  assert.equal(capped.length, model.AUDIO_VOLUME_KEYFRAMES_MAX);

  // AudioLanes.nudgeAudioTrim deletes clip.volume_keyframes when trimming past the last keyframe
  const {lanes, state} = makeEditor();
  const clip = state.audio_clips[0];
  model.setAudioClipMix(clip, {volume_keyframes: [{t_sec: 7.5, gain_db: -12}]});
  lanes.render(240);
  lanes.nudgeAudioTrim('audio4', 'right', -24); // 8.0s -> 7.0s, dropping kf at 7.5s
  assert.equal(clip.duration, 7);
  assert.equal(Object.hasOwn(clip, 'volume_keyframes'), false, 'trimming past last keyframe deletes volume_keyframes from live clip');
});

test('gain-bar hitbox is hidden and non-focusable when volume_keyframes are active, and restored when cleared', () => {
  const {lanes, state} = makeEditor();
  const clip = state.audio_clips[0];
  const clipElBefore = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-clip') && n.dataset.audioSlot === 'audio4');
  assert.equal(clipElBefore._mixOverlay.gainBar.hidden, false);
  assert.equal(clipElBefore._mixOverlay.gainBar.tabIndex, 0);
  assert.equal(clipElBefore._mixOverlay.gainBar.getAttribute('aria-hidden'), null);

  model.setAudioClipMix(clip, {volume_keyframes: [{t_sec: 2, gain_db: -6}]});
  lanes.render(240);
  const clipElWithKfs = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-clip') && n.dataset.audioSlot === 'audio4');
  assert.equal(clipElWithKfs._mixOverlay.gainBar.dataset.hasKeyframes, '1');
  assert.equal(clipElWithKfs._mixOverlay.gainBar.hidden, true);
  assert.equal(clipElWithKfs._mixOverlay.gainBar.tabIndex, -1);
  assert.equal(clipElWithKfs._mixOverlay.gainBar.getAttribute('aria-hidden'), 'true');

  model.setAudioClipMix(clip, {volume_keyframes: []});
  lanes.render(240);
  const clipElCleared = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-clip') && n.dataset.audioSlot === 'audio4');
  assert.equal(clipElCleared._mixOverlay.gainBar.dataset.hasKeyframes, '0');
  assert.equal(clipElCleared._mixOverlay.gainBar.hidden, false);
  assert.equal(clipElCleared._mixOverlay.gainBar.tabIndex, 0);
  assert.equal(clipElCleared._mixOverlay.gainBar.getAttribute('aria-hidden'), null);
});

test('SequencePlayer handles duplicate-t_sec step changes via linearRampToValueAtTime + setValueAtTime', () => {
  const prevAudioCtx = globalThis.AudioContext;
  const createdGains = [];
  class FakeAudioContext {
    constructor() {
      this.currentTime = 5;
      this.state = 'running';
      this.destination = {kind: 'destination'};
    }
    createMediaElementSource(el) {
      return {el, connect() {}, disconnect() {}};
    }
    createGain() {
      const node = {
        gain: {
          value: 1,
          setCalls: [],
          cancelCalls: [],
          rampCalls: [],
          cancelScheduledValues(t) { this.cancelCalls.push(t); },
          setValueAtTime(v, t) { this.value = v; this.setCalls.push([v, t]); },
          linearRampToValueAtTime(v, t) { this.rampCalls.push([v, t]); },
        },
        connect() {},
        disconnect() {},
      };
      createdGains.push(node);
      return node;
    }
    close() { return Promise.resolve(); }
  }
  globalThis.AudioContext = FakeAudioContext;
  try {
    const kfs = [
      {t_sec: 0, gain_db: -12},
      {t_sec: 0, gain_db: 0},
      {t_sec: 1, gain_db: 0},
      {t_sec: 1, gain_db: -12},
      {t_sec: 2, gain_db: -12},
    ];
    const playlist = makePlaylistWithMix([
      {slot: 'audio4', file: {filename: 'music.wav'}, start: 0, source_start: 0, duration: 4, in_full_video: true, volume_keyframes: kfs},
    ]);
    const track = playlist.audioTracks[0];
    const gDuck = dbToLinear(-12);
    // Right-limit at t=0.0 is 0 dB (1.0), at t=1.0 is -12 dB (gDuck)
    assert.ok(Math.abs(computeTrackMixGain(track, playlist.audioTracks, 0.0) - 1.0) < 1e-5);
    assert.ok(Math.abs(computeTrackMixGain(track, playlist.audioTracks, 0.999) - 1.0) < 1e-5);
    assert.ok(Math.abs(computeTrackMixGain(track, playlist.audioTracks, 1.0) - gDuck) < 1e-5);

    const player = new SequencePlayer(playlist);
    player.play();
    const g = createdGains[0].gain;
    // At ctxTime = 5 + 1 = 6: ramp to left-limit (1.0), then step to right-limit (gDuck)
    const stepRamp = g.rampCalls.find(([, t]) => Math.abs(t - 6) < 1e-3);
    const stepSet = g.setCalls.find(([, t]) => Math.abs(t - 6) < 1e-3);
    assert.ok(stepRamp, 'ramps to left-limit at step timestamp');
    assert.ok(Math.abs(stepRamp[0] - 1.0) < 1e-4, 'left-limit before step holds 0 dB');
    assert.ok(stepSet, 'steps to right-limit via setValueAtTime at step timestamp');
    assert.ok(Math.abs(stepSet[0] - gDuck) < 1e-4, 'right-limit after step drops to -12 dB');
    player.destroy();
  } finally {
    globalThis.AudioContext = prevAudioCtx;
  }
});

test('multi-segment box_windows audio clips project volume_keyframes into each segment window', () => {
  const state = model.parseState(JSON.stringify({
    requires: ['box-audio-windows-1', model.AUDIO_MIX_FEATURE],
    boxes: [
      {id: 'b1', frames: 96, exact: true},  // 0..4s
      {id: 'b2', frames: 48, exact: true},  // 4..6s (silent gap)
      {id: 'b3', frames: 96, exact: true},  // 6..10s
    ],
    audio_clips: [
      {
        slot: 'audio4',
        file: {type: 'input', filename: 'music.wav'},
        start: 0,
        source_start: 0,
        duration: 10,
        source_duration: 12,
        box_windows: {
          by_box: {
            b1: {offset: 0, source_start: 0, duration: 4},
            b3: {offset: 0, source_start: 6, duration: 4},
          },
        },
        volume_keyframes: [
          {t_sec: 1.0, gain_db: -6},
          {t_sec: 8.0, gain_db: -12},
        ],
      },
    ],
  }));
  const editor = {
    state,
    readOnly: [],
    playheadFrame: 0,
    host: {
      connected: () => ({audios: []}),
      viewUrl: () => '',
      undoStep() {},
    },
    commit() { lanes.render(240); },
    inspect() {},
    promptDraftsReady: () => true,
  };
  const lanes = new AudioLanes(editor);
  lanes.render(240);
  const segEls = all(lanes.lanes).filter((n) => n.classList?.contains('h3ct-audio-clip') && n.dataset.audioSlot === 'audio4');
  assert.equal(segEls.length, 2, 'renders 2 box_windows segments');

  const seg0Kfs = all(segEls[0]).filter((n) => n.dataset?.mixHandle === 'keyframe');
  const seg1Kfs = all(segEls[1]).filter((n) => n.dataset?.mixHandle === 'keyframe');
  assert.equal(seg0Kfs.length, 1, 'segment 0 renders only keyframes in [0, 4s]');
  assert.equal(seg0Kfs[0].dataset.kfIndex, '0');
  assert.equal(seg0Kfs[0].style.left, '25.00%'); // 1.0 / 4.0 = 25%

  assert.equal(seg1Kfs.length, 1, 'segment 1 renders only keyframes in [6, 10s]');
  assert.equal(seg1Kfs[0].dataset.kfIndex, '1');
  assert.equal(seg1Kfs[0].style.left, '50.00%'); // (8.0 - 6.0) / 4.0 = 50%

  // Alt-click at 25% of segment 1 (t = 6.0 + 1.0 = 7.0s) inserts at t_sec = 7.0, not 1.0
  segEls[1].getBoundingClientRect = () => ({left: 0, top: 0, width: 400, height: 42});
  segEls[1].dispatchEvent({
    type: 'pointerdown',
    button: 0,
    altKey: true,
    clientX: 100,
    clientY: 21,
    target: segEls[1],
    preventDefault() {},
    stopPropagation() {},
  });
  assert.deepEqual(
    state.audio_clips[0].volume_keyframes.map((k) => k.t_sec),
    [1, 7, 8],
  );
});

test('clip labels show keyframe count instead of overridden gain_db in both AudioLanes and ExpandedTimeline', async () => {
  globalThis.window ??= globalThis;
  globalThis.innerWidth ??= 1440;
  globalThis.innerHeight ??= 900;
  globalThis.localStorage ??= { getItem: () => null, setItem() {} };
  globalThis.matchMedia ??= () => ({ matches: false, addEventListener() {}, removeEventListener() {} });

  const { ExpandedTimeline } = await import('../../web/h3c_expanded_timeline.mjs');
  const { editor, lanes, state } = makeEditor();
  editor.audioLanes = lanes;
  editor.host.audioInfo = async () => ({ duration: 20 });
  const clip = state.audio_clips[0];
  model.setAudioClipMix(clip, {
    gain_db: -6,
    volume_keyframes: [
      { t_sec: 1, gain_db: 0 },
      { t_sec: 4, gain_db: -12 },
    ],
  });
  lanes.renderLanes(800);

  const expanded = new ExpandedTimeline(editor);
  editor.expandedTimeline = expanded;
  expanded.active = true;
  expanded.render();

  const compactLabel = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-label') && n.textContent?.includes('@audio4'));
  assert.ok(compactLabel, 'compact audio label rendered');
  assert.ok(compactLabel.textContent.includes('· 2 kf'), `compact label should show keyframe count, got: ${compactLabel.textContent}`);
  assert.equal(compactLabel.textContent.includes('-6.0 dB'), false, 'compact label should not show overridden flat gain_db');

  const expandedLabel = all(expanded.audioTrack).find((n) => n.classList?.contains('h3cet-audio-meta') && n.textContent?.includes('@audio4'));
  assert.ok(expandedLabel, 'expanded audio meta label rendered');
  assert.ok(expandedLabel.textContent.includes('· 2 kf'), `expanded label should show keyframe count, got: ${expandedLabel.textContent}`);
  assert.equal(expandedLabel.textContent.includes('-6.0 dB'), false, 'expanded label should not show overridden flat gain_db');

  // Clearing keyframes restores flat gain_db in both views
  model.setAudioClipMix(clip, { volume_keyframes: [] });
  lanes.renderLanes(800);
  expanded.render();

  const compactRestored = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-label') && n.textContent?.includes('@audio4'));
  const expandedRestored = all(expanded.audioTrack).find((n) => n.classList?.contains('h3cet-audio-meta') && n.textContent?.includes('@audio4'));
  assert.ok(compactRestored.textContent.includes('-6.0 dB'));
  assert.equal(compactRestored.textContent.includes(' kf'), false);
  assert.ok(expandedRestored.textContent.includes('-6.0 dB'));
  assert.equal(expandedRestored.textContent.includes(' kf'), false);
});

test('disjoint multi-segment clips keep segStart keyframes, preserve overlayOpts on fade drag, and guard live.duration < segStart', () => {
  // 1) Disjoint segments [0, 4] and [6, 10] with keyframe right at segStart = 6.0
  const state = model.parseState(JSON.stringify({
    requires: ['box-audio-windows-1', model.AUDIO_MIX_FEATURE],
    boxes: [
      {id: 'b1', frames: 96, exact: true},  // 0..4s
      {id: 'b2', frames: 48, exact: true},  // 4..6s (silent gap)
      {id: 'b3', frames: 96, exact: true},  // 6..10s
    ],
    audio_clips: [
      {
        slot: 'audio4',
        file: {type: 'input', filename: 'music.wav'},
        start: 0,
        source_start: 0,
        duration: 10,
        source_duration: 12,
        box_windows: {
          by_box: {
            b1: {offset: 0, source_start: 0, duration: 4},
            b3: {offset: 0, source_start: 6, duration: 4},
          },
        },
        volume_keyframes: [
          {t_sec: 1.0, gain_db: -6},
          {t_sec: 6.0, gain_db: -18},
          {t_sec: 8.0, gain_db: 0},
        ],
      },
    ],
  }));
  const editor = {
    state,
    readOnly: [],
    playheadFrame: 0,
    host: { connected: () => ({audios: []}), viewUrl: () => '', undoStep() {} },
    commit() { lanes.render(240); },
    inspect() {},
    promptDraftsReady: () => true,
  };
  const lanes = new AudioLanes(editor);
  lanes.render(240);
  const segEls = all(lanes.lanes).filter((n) => n.classList?.contains('h3ct-audio-clip') && n.dataset.audioSlot === 'audio4');
  assert.equal(segEls.length, 2);

  const seg1Kfs = all(segEls[1]).filter((n) => n.dataset?.mixHandle === 'keyframe');
  assert.equal(seg1Kfs.length, 2, 'disjoint segment 1 includes keyframe at segStart (6.0s) and 8.0s');
  assert.equal(seg1Kfs[0].dataset.kfIndex, '1');
  assert.equal(seg1Kfs[0].style.left, '0.00%');

  // Fade-out drag on segment 1 preserves overlayOpts (keyframe curve stays in segment 1 coordinates, not offset 0)
  const prevWin = globalThis.window;
  const winListeners = new Map();
  globalThis.window = {
    addEventListener(type, fn) {
      if (!winListeners.has(type)) winListeners.set(type, new Set());
      winListeners.get(type).add(fn);
    },
    removeEventListener(type, fn) { winListeners.get(type)?.delete(fn); },
    dispatchEvent(evt) { for (const fn of [...(winListeners.get(evt.type) ?? [])]) fn(evt); return true; },
  };
  try {
    segEls[1].getBoundingClientRect = () => ({left: 0, top: 0, width: 400, height: 42});
    const ptsBeforeFade = segEls[1]._mixOverlay.gainCurve.getAttribute('points');
    const fadeOutHandle = all(segEls[1]).find((n) => n.dataset?.mixHandle === 'fade-out');
    fadeOutHandle.dispatchEvent({type: 'pointerdown', button: 0, pointerId: 12, clientX: 400, clientY: 10, preventDefault() {}, stopPropagation() {}});
    lanes.root.dispatchEvent({type: 'pointermove', pointerId: 12, clientX: 350, clientY: 10, preventDefault() {}});
    const ptsDuringFade = segEls[1]._mixOverlay.gainCurve.getAttribute('points');
    // At x=0.00 (t=6.0s), gain is -18 dB -> (24 - (-18)) / 84 * 100 = 50.00%, NOT -6 dB (35.71% from offset 0)
    assert.ok(ptsDuringFade.startsWith('0.00,50.00'), `fade drag on segment 1 should keep segStart=6s offset, got: ${ptsDuringFade}`);
    globalThis.window.dispatchEvent({type: 'keydown', key: 'Escape', preventDefault() {}, stopPropagation() {}});
    assert.equal(segEls[1]._mixOverlay.gainCurve.getAttribute('points'), ptsBeforeFade, 'Escape restores segment 1 curve with overlayOpts');
  } finally {
    globalThis.window = prevWin;
  }

  // Guard: when live.duration < segStart, Alt-click on segment 1 does not insert an out-of-segment keyframe
  state.audio_clips[0].duration = 5;
  const countBeforeGuard = state.audio_clips[0].volume_keyframes.length;
  segEls[1].dispatchEvent({
    type: 'pointerdown',
    button: 0,
    altKey: true,
    clientX: 100,
    clientY: 21,
    target: segEls[1],
    preventDefault() {},
    stopPropagation() {},
  });
  assert.equal(state.audio_clips[0].volume_keyframes.length, countBeforeGuard, 'Alt-click guarded when live.duration < segStart');

  // 2) Contiguous segments [0, 4] and [4, 8] with keyframe at seam t_sec = 4.0 render it on segment 0 only
  const contigState = model.parseState(JSON.stringify({
    requires: ['box-audio-windows-1', model.AUDIO_MIX_FEATURE],
    boxes: [
      {id: 'b1', frames: 96, exact: true},
      {id: 'b2', frames: 96, exact: true},
    ],
    audio_clips: [
      {
        slot: 'audio4',
        file: {type: 'input', filename: 'music.wav'},
        start: 0,
        source_start: 0,
        duration: 8,
        source_duration: 10,
        box_windows: {
          by_box: {
            b1: {offset: 0, source_start: 0, duration: 4},
            b2: {offset: 0, source_start: 4, duration: 4},
          },
        },
        volume_keyframes: [
          {t_sec: 4.0, gain_db: -6},
          {t_sec: 6.0, gain_db: -12},
        ],
      },
    ],
  }));
  const contigEditor = { ...editor, state: contigState, commit() { contigLanes.render(192); } };
  const contigLanes = new AudioLanes(contigEditor);
  contigLanes.render(192);
  const contigSegs = all(contigLanes.lanes).filter((n) => n.classList?.contains('h3ct-audio-clip') && n.dataset.audioSlot === 'audio4');
  assert.equal(all(contigSegs[0]).filter((n) => n.dataset?.mixHandle === 'keyframe').length, 1, 'seam keyframe renders on segment 0');
  assert.equal(all(contigSegs[1]).filter((n) => n.dataset?.mixHandle === 'keyframe').length, 1, 'contiguous segment 1 excludes seam keyframe at 4.0s');
});

test('SequencePlayer reschedules volume_keyframes automation on clearRegion() while playing and on updatePlaylist()', () => {
  const prevAudioCtx = globalThis.AudioContext;
  const createdGains = [];
  class FakeAudioContext {
    constructor() {
      this.currentTime = 10;
      this.state = 'running';
      this.destination = {kind: 'destination'};
    }
    createMediaElementSource(el) { return {el, connect() {}, disconnect() {}}; }
    createGain() {
      const node = {
        gain: {
          value: 1,
          setCalls: [],
          cancelCalls: [],
          rampCalls: [],
          cancelScheduledValues(t) { this.cancelCalls.push(t); },
          setValueAtTime(v, t) { this.value = v; this.setCalls.push([v, t]); },
          linearRampToValueAtTime(v, t) { this.rampCalls.push([v, t]); },
        },
        connect() {},
        disconnect() {},
      };
      createdGains.push(node);
      return node;
    }
    close() { return Promise.resolve(); }
  }
  globalThis.AudioContext = FakeAudioContext;
  try {
    const kfs = [
      {t_sec: 0, gain_db: 0},
      {t_sec: 1, gain_db: -12},
      {t_sec: 3, gain_db: -12},
      {t_sec: 4, gain_db: 0},
    ];
    const playlist = makePlaylistWithMix([
      {slot: 'audio4', file: {filename: 'music.wav'}, start: 0, source_start: 0, duration: 4, in_full_video: true, volume_keyframes: kfs},
    ]);
    const player = new SequencePlayer(playlist);
    // Play a region [0, 2]: ramps should stop at t=2s (ctxTime=12)
    player.playRegion({start: 0, end: 2, loop: false});
    const g = createdGains[0].gain;
    assert.equal(g.rampCalls.some(([, t]) => t > 12.01), false, 'region caps ramps at region.end');

    // clearRegion() while playing should reschedule ramps past 2s up to duration (4s -> ctxTime=14)
    g.rampCalls.length = 0;
    const cancelsBeforeClear = g.cancelCalls.length;
    player.clearRegion();
    assert.ok(g.cancelCalls.length > cancelsBeforeClear, 'clearRegion cancels old region-capped ramps');
    assert.ok(g.rampCalls.some(([, t]) => Math.abs(t - 13) < 1e-3), 'reschedules t=3s ramp after clearRegion');
    assert.ok(g.rampCalls.some(([, t]) => Math.abs(t - 14) < 1e-3), 'reschedules t=4s ramp after clearRegion');

    // updatePlaylist() with same active segment reschedules ramps after updating region/horizon
    const nextPlaylist = makePlaylistWithMix([
      {slot: 'audio4', file: {filename: 'music.wav'}, start: 0, source_start: 0, duration: 4, in_full_video: true, volume_keyframes: [
        {t_sec: 0, gain_db: 0},
        {t_sec: 2.5, gain_db: -6},
      ]},
    ]);
    nextPlaylist.key = `${playlist.key}-updated`;
    g.rampCalls.length = 0;
    const cancelsBeforeUpdate = g.cancelCalls.length;
    player.updatePlaylist(nextPlaylist);
    assert.ok(g.cancelCalls.length > cancelsBeforeUpdate, 'updatePlaylist cancels old ramps');
    assert.ok(g.rampCalls.some(([, t]) => Math.abs(t - 12.5) < 1e-3), 'updatePlaylist reschedules updated keyframe ramp at 2.5s');

    player.destroy();
  } finally {
    globalThis.AudioContext = prevAudioCtx;
  }
});

test('updateMixOverlay preserves keyframe and fade steppers across re-renders while closing hidden gainBar stepper', () => {
  try {
    const {lanes, state} = makeEditor();
    const clip = state.audio_clips[0];
    model.setAudioClipMix(clip, {volume_keyframes: [{t_sec: 2, gain_db: -12}]});
    lanes.renderLanes(800);

    // 1) Open keyframe node inline stepper and click '+' twice across re-renders
    const kfNode = all(lanes.lanes).find((n) => n.dataset?.mixHandle === 'keyframe' && n.dataset.audioSlot === 'audio4');
    assert.ok(kfNode, 'keyframe handle rendered');
    const kfHandleKey = kfNode.dataset.handleKey;
    kfNode.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
    const kfStepper = getActiveHandleStepper();
    assert.ok(kfStepper, 'clicking keyframe node opens inline stepper');
    assert.equal(kfStepper.dataset.forHandle, kfHandleKey);

    const incBtn = all(kfStepper).find((n) => n.dataset?.step === 'inc');
    assert.ok(incBtn, 'stepper has + increment button');
    incBtn.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
    assert.equal(clip.volume_keyframes[0].gain_db, -11, 'first + click raises keyframe gain by 1 dB');
    assert.equal(getActiveHandleStepper()?.dataset?.forHandle, kfHandleKey, 'keyframe stepper stays open after first + click re-render');

    incBtn.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
    assert.equal(clip.volume_keyframes[0].gain_db, -10, 'second + click raises keyframe gain by another 1 dB');
    assert.equal(getActiveHandleStepper()?.dataset?.forHandle, kfHandleKey, 'keyframe stepper stays open across repeated + clicks');

    // 2) Fade handle stepper on a keyframed clip also survives audio lane re-renders
    const fadeInHandle = all(lanes.lanes).find((n) => n.dataset?.mixHandle === 'fade-in' && n.dataset.audioSlot === 'audio4');
    assert.ok(fadeInHandle, 'fade-in handle rendered');
    const fadeHandleKey = fadeInHandle.dataset.handleKey;
    fadeInHandle.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
    assert.equal(getActiveHandleStepper()?.dataset?.forHandle, fadeHandleKey);
    lanes.renderLanes(800);
    assert.equal(getActiveHandleStepper()?.dataset?.forHandle, fadeHandleKey, 'fade stepper survives keyframed clip re-render');

    // 3) Hiding an open gainBar stepper when keyframes are added closes it
    model.setAudioClipMix(clip, {volume_keyframes: []});
    lanes.renderLanes(800);
    const gainBar = all(lanes.lanes).find((n) => n.dataset?.mixHandle === 'gain' && n.dataset.audioSlot === 'audio4');
    assert.ok(gainBar, 'gainBar rendered when clip has no keyframes');
    gainBar.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
    assert.equal(getActiveHandleStepper()?.dataset?.forHandle, gainBar.dataset.handleKey, 'clicking gainBar opens its inline stepper');

    model.setAudioClipMix(clip, {volume_keyframes: [{t_sec: 3, gain_db: -6}]});
    lanes.renderLanes(800);
    assert.equal(getActiveHandleStepper(), null, 'hiding gainBar closes its open stepper');
  } finally {
    closeHandleStepper();
  }
});

test('buildAudioTracks, computeTrackMixGain, and _scheduleTrackGainAutomation evaluate volume_keyframes in clip-elapsed source time across an inserted bridge', () => {
  const prevAudioCtx = globalThis.AudioContext;
  class FakeGainParam {
    constructor() {
      this.value = 1;
      this.setCalls = [];
      this.rampCalls = [];
      this.cancelCalls = [];
    }
    setValueAtTime(v, t) { this.setCalls.push([v, t]); this.value = v; }
    linearRampToValueAtTime(v, t) { this.rampCalls.push([v, t]); this.value = v; }
    cancelScheduledValues(t) { this.cancelCalls.push(t); }
  }
  class FakeAudioContext {
    constructor() {
      this.state = 'running';
      this.currentTime = 0;
      this.destination = {connect() {}};
      this.createdGains = [];
    }
    createMediaElementSource() { return {connect() {}, disconnect() {}}; }
    createGain() {
      const g = {gain: new FakeGainParam(), connect() {}, disconnect() {}};
      this.createdGains.push(g);
      return g;
    }
    createAnalyser() { return {fftSize: 256, smoothingTimeConstant: 0.7, connect() {}, disconnect() {}, getFloatTimeDomainData() {}}; }
    resume() { return Promise.resolve(); }
    close() { return Promise.resolve(); }
  }
  globalThis.AudioContext = FakeAudioContext;
  try {
    // 6.0s clip with -24 dB duck at t_sec=4.0 spanning a 48-frame (2.0s) inserted bridge at t=2.0
    const state = {
      version: 1,
      boxes: [
        {id: 'b1', frames: 48, exact: true},
        {id: 'b2', frames: 96, exact: true, cut: true},
      ],
      bridges: [
        {before: 'b2', mode: 'insert', frames: 48},
      ],
      audio_clips: [
        {
          slot: 'audio4',
          file: {type: 'input', filename: 'music.wav'},
          start: 0,
          source_start: 0,
          duration: 6.0,
          in_full_video: true,
          volume_keyframes: [
            {t_sec: 0.0, gain_db: 0},
            {t_sec: 3.5, gain_db: 0},
            {t_sec: 4.0, gain_db: -24},
          ],
        },
      ],
    };
    const status = {
      ok: true,
      boxes: [
        {id: 'b1', status: 'done', video: {file: {filename: 'b1.mp4'}, frames: 48, fps: 24, width: 640, height: 360}},
        {id: 'b2', status: 'done', video: {file: {filename: 'b2.mp4'}, frames: 96, fps: 24, width: 640, height: 360}},
      ],
      bridges: [
        {box: 'b2', mode: 'insert', status: 'done', video: {file: {filename: 'br1.mp4'}, frames: 48, fps: 24, width: 640, height: 360}},
      ],
    };
    const playlist = buildSequencePlaylist(state, status, viewUrl);
    assert.equal(playlist.audioTracks.length, 1);
    const track = playlist.audioTracks[0];
    assert.equal(track.windows.length, 2, 'split into 2 output windows around 2.0s bridge');
    assert.ok(Math.abs(track.windows[0].outputStartSec - 0.0) < 1e-6);
    assert.ok(Math.abs(track.windows[0].outputEndSec - 2.0) < 1e-6);
    assert.ok(Math.abs(track.windows[1].outputStartSec - 4.0) < 1e-6);
    assert.ok(Math.abs(track.windows[1].outputEndSec - 8.0) < 1e-6);
    assert.ok(Math.abs(track.windows[1].sourceStartSec - 2.0) < 1e-6);
    assert.equal(track.windows[1].clipSourceStartSec, 0);

    const duckGain = Math.pow(10, -24 / 20);
    // At output_t = 4.0 (source 2.0s), gain must be 0 dB (1.0), NOT -24 dB
    assert.ok(Math.abs(computeTrackMixGain(track, playlist.audioTracks, 4.0) - 1.0) < 1e-6, 'output_t=4.0 is 0 dB');
    // At output_t = 5.5 (source 3.5s), gain is still 0 dB
    assert.ok(Math.abs(computeTrackMixGain(track, playlist.audioTracks, 5.5) - 1.0) < 1e-6, 'output_t=5.5 is 0 dB');
    // At output_t = 6.0 (source 4.0s), gain must be -24 dB
    assert.ok(Math.abs(computeTrackMixGain(track, playlist.audioTracks, 6.0) - duckGain) < 1e-5, 'output_t=6.0 is -24 dB');

    // Verify _computeCachedTrackGain and _scheduleTrackGainAutomation match
    const player = new SequencePlayer(playlist, {loop: false});
    const meta = player._cachedAudioTracksBySlot.get('audio4');
    assert.ok(Math.abs(player._computeCachedTrackGain(meta, 4.0) - 1.0) < 1e-6, 'cached gain at output_t=4.0 is 0 dB');
    assert.ok(Math.abs(player._computeCachedTrackGain(meta, 6.0) - duckGain) < 1e-5, 'cached gain at output_t=6.0 is -24 dB');

    player.play();
    const chain = player._audioNodes.get('audio4');
    assert.ok(chain?.gainNode?.gain, 'audio GainNode created');
    const rampAt6 = chain.gainNode.gain.rampCalls.find(([, t]) => Math.abs(t - 6.0) < 1e-3);
    assert.ok(rampAt6, 'schedules duck ramp at output_t=6.0');
    assert.ok(Math.abs(rampAt6[0] - duckGain) < 1e-5, 'scheduled duck ramp target is -24 dB');
    const rampAt4 = chain.gainNode.gain.rampCalls.find(([, t]) => Math.abs(t - 4.0) < 1e-3);
    assert.ok(rampAt4, 'schedules window-resume event at output_t=4.0');
    assert.ok(Math.abs(rampAt4[0] - 1.0) < 1e-5, 'scheduled gain at output_t=4.0 is 0 dB');
    player.destroy();
  } finally {
    globalThis.AudioContext = prevAudioCtx;
  }
});

test('buildAudioTracks and computeTrackMixGain evaluate volume_keyframes in reverse for reversed box_windows', () => {
  const state = {
    version: 1,
    requires: ['box-audio-windows-1', 'clip-edits-1', model.AUDIO_MIX_FEATURE],
    boxes: [
      {id: 'b1', frames: 96, exact: true, reverse: true}, // 0..4s reversed
    ],
    audio_clips: [
      {
        slot: 'audio4',
        file: {type: 'input', filename: 'music.wav'},
        start: 0,
        source_start: 0,
        duration: 4.0,
        in_full_video: true,
        box_windows: {
          version: 1,
          placement: {start: 0, source_start: 0, duration: 4.0},
          by_box: {
            b1: {offset: 0, source_start: 0, duration: 4.0},
          },
        },
        volume_keyframes: [
          {t_sec: 0.0, gain_db: 0},
          {t_sec: 1.0, gain_db: -24},
          {t_sec: 4.0, gain_db: 0},
        ],
      },
    ],
  };
  const status = {
    ok: true,
    boxes: [{id: 'b1', status: 'done', video: {file: {filename: 'b1.mp4'}, frames: 96, fps: 24, width: 640, height: 360}}],
  };
  const playlist = buildSequencePlaylist(state, status, viewUrl);
  assert.equal(playlist.audioTracks.length, 1);
  const track = playlist.audioTracks[0];
  assert.equal(track.windows.length, 1);
  assert.equal(track.windows[0].reverse, true, 'preserves reverse flag on playback window');

  const duckGain = Math.pow(10, -24 / 20);
  // In reverse over [0, 4s], source t_sec=1.0 plays at output_t = 4.0 - 1.0 = 3.0s
  assert.ok(Math.abs(computeTrackMixGain(track, playlist.audioTracks, 3.0) - duckGain) < 1e-5, 'duck fires at output_t=3.0 (source 1.0s)');
  assert.ok(Math.abs(computeTrackMixGain(track, playlist.audioTracks, 0.0) - 1.0) < 1e-6, 'output_t=0.0 evaluates source 4.0s (0 dB)');
  // At output_t = 4.0 (source 0.0s), gain is 0 dB
  assert.ok(Math.abs(computeTrackMixGain(track, playlist.audioTracks, 4.0) - 1.0) < 1e-6, 'output_t=4.0 evaluates source 0.0s (0 dB)');
});

test('resolveTrackKeyframeTime and _scheduleTrackGainAutomation step cleanly at adjacent forward->reversed window boundary', () => {
  const prevAudioCtx = globalThis.AudioContext;
  class FakeGainParam {
    constructor() { this.value = 1; this.setCalls = []; this.rampCalls = []; this.cancelCalls = []; }
    setValueAtTime(v, t) { this.setCalls.push([v, t]); this.value = v; }
    linearRampToValueAtTime(v, t) { this.rampCalls.push([v, t]); this.value = v; }
    cancelScheduledValues(t) { this.cancelCalls.push(t); }
  }
  class FakeAudioContext {
    constructor() {
      this.state = 'running';
      this.currentTime = 0;
      this.destination = {connect() {}};
      this.createdGains = [];
    }
    createMediaElementSource() { return {connect() {}, disconnect() {}}; }
    createGain() {
      const g = {gain: new FakeGainParam(), connect() {}, disconnect() {}};
      this.createdGains.push(g);
      return g;
    }
    createAnalyser() { return {fftSize: 256, smoothingTimeConstant: 0.7, connect() {}, disconnect() {}, getFloatTimeDomainData() {}}; }
    resume() { return Promise.resolve(); }
    close() { return Promise.resolve(); }
  }
  globalThis.AudioContext = FakeAudioContext;
  try {
    // Adjacent boxes: b1 (0..2s forward) + b2 (2..4s reversed)
    // Keyframes: 0s -> 0 dB, 2s -> -24 dB, 4s -> 0 dB
    // At t = 2.0s: left-limit (end of w0 forward) is source 2.0s (-24 dB),
    // right-limit (start of w1 reversed) is source 4.0s (0 dB).
    const state = {
      version: 1,
      requires: ['box-audio-windows-1', 'clip-edits-1', model.AUDIO_MIX_FEATURE],
      boxes: [
        {id: 'b1', frames: 48, exact: true},
        {id: 'b2', frames: 48, exact: true, cut: true, reverse: true},
      ],
      audio_clips: [
        {
          slot: 'audio4',
          file: {type: 'input', filename: 'music.wav'},
          start: 0,
          source_start: 0,
          duration: 4.0,
          in_full_video: true,
          box_windows: {
            version: 1,
            placement: {start: 0, source_start: 0, duration: 4.0},
            by_box: {
              b1: {offset: 0, source_start: 0, duration: 2.0},
              b2: {offset: 0, source_start: 2.0, duration: 2.0},
            },
          },
          volume_keyframes: [
            {t_sec: 0.0, gain_db: 0},
            {t_sec: 2.0, gain_db: -24},
            {t_sec: 4.0, gain_db: 0},
          ],
        },
      ],
    };
    const status = {
      ok: true,
      boxes: [
        {id: 'b1', status: 'done', video: {file: {filename: 'b1.mp4'}, frames: 48, fps: 24, width: 640, height: 360}},
        {id: 'b2', status: 'done', video: {file: {filename: 'b2.mp4'}, frames: 48, fps: 24, width: 640, height: 360}},
      ],
    };
    const playlist = buildSequencePlaylist(state, status, viewUrl);
    assert.equal(playlist.audioTracks.length, 1);
    const track = playlist.audioTracks[0];
    assert.equal(track.windows.length, 2);
    assert.equal(track.windows[0].reverse, false);
    assert.equal(track.windows[1].reverse, true);

    const duckGain = Math.pow(10, -24 / 20);
    assert.ok(
      Math.abs(computeTrackMixGain(track, playlist.audioTracks, 2.0, {side: 'left'}) - duckGain) < 1e-5,
      'left-limit at boundary t=2.0s evaluates end of forward w0 (-24 dB)',
    );
    assert.ok(
      Math.abs(computeTrackMixGain(track, playlist.audioTracks, 2.0, {side: 'right'}) - 1.0) < 1e-5,
      'right-limit at boundary t=2.0s evaluates start of reversed w1 (source 4.0s -> 0 dB)',
    );

    const player = new SequencePlayer(playlist, {loop: false});
    player.play();
    const chain = player._audioNodes.get('audio4');
    assert.ok(chain?.gainNode?.gain, 'audio GainNode created');
    const rampToDuckAt2 = chain.gainNode.gain.rampCalls.find(([v, t]) => Math.abs(t - 2.0) < 1e-3 && Math.abs(v - duckGain) < 1e-4);
    const stepToUnityAt2 = chain.gainNode.gain.setCalls.find(([v, t]) => Math.abs(t - 2.0) < 1e-3 && Math.abs(v - 1.0) < 1e-4);
    assert.ok(rampToDuckAt2, 'schedules ramp down to -24 dB arriving at t=2.0s');
    assert.ok(stepToUnityAt2, 'schedules instantaneous step up to 0 dB entering reversed w1 at t=2.0s');
    player.destroy();
  } finally {
    globalThis.AudioContext = prevAudioCtx;
  }
});

test('ExpandedTimeline audio mix overlay maps bridge-split and reversed segments in clip-elapsed source time', () => {
  // 1. Bridge-split 6.0s clip across a 48f (2.0s) inserted bridge:
  //    seg 0: output [0, 2], source [0, 2]
  //    seg 1: output [4, 8], source [2, 6]
  //    Keyframe at t_sec=4.0 must appear at 50% of seg 1 (NOT 0%).
  const bridgeState = model.parseState(JSON.stringify({
    boxes: [
      {id: 'b1', frames: 48, exact: true},
      {id: 'b2', frames: 96, exact: true, cut: true},
    ],
    bridges: [
      {before: 'b2', mode: 'insert', frames: 48, kept: true},
    ],
    audio_clips: [
      {
        slot: 'audio4',
        title: 'Bridge Split',
        file: {type: 'input', filename: 'split.wav'},
        start: 0.0,
        source_start: 0.0,
        duration: 6.0,
        source_duration: 10.0,
        in_full_video: true,
        gain_db: 0,
        volume_keyframes: [
          {t_sec: 0.0, gain_db: 0},
          {t_sec: 4.0, gain_db: -24},
        ],
      },
    ],
  }));
  const makeExpEditor = (st) => {
    const ed = {
      state: st,
      playheadFrame: 0,
      readOnly: [],
      selected: 0,
      status: {ok: true, boxes: []},
      host: {
        connected: () => ({images: [], audios: [], videos: [], video_audios: []}),
        viewUrl,
        context: () => 39,
        undoStep: () => {},
        settings: () => ({width: 960, height: 540}),
      },
      commit() { exp.render(); },
      promptDraftsReady: () => true,
    };
    const exp = new ExpandedTimeline(ed, {onClose: () => {}});
    exp.active = true;
    exp.render();
    return {ed, exp};
  };

  const {exp: bridgeExp} = makeExpEditor(bridgeState);
  const clipBars = all(bridgeExp.audioTrack).filter((n) => n.classList?.contains('h3cet-audio-clip') && n.dataset?.audioSlot === 'audio4');
  assert.equal(clipBars.length, 2, 'renders 2 split segment bars around bridge');
  const seg1KfNode = all(clipBars[1]).find((n) => n.classList?.contains('h3ct-audio-kf-node'));
  assert.ok(seg1KfNode, 'post-bridge segment renders keyframe at t_sec=4.0');
  assert.equal(seg1KfNode.style.left, '50.00%', 't_sec=4.0 sits at 50% of post-bridge segment [source 2..6s]');

  // Playhead at base frame 72 (3.0s base -> output 5.0s -> 1.0s into post-bridge seg 1 -> source 3.0s)
  bridgeExp.placePlayhead(72);
  assert.equal(bridgeExp.addAudioKeyframeAtPlayhead('audio4'), true);
  assert.ok(
    bridgeState.audio_clips[0].volume_keyframes.some((k) => Math.abs(k.t_sec - 3.0) < 1e-3),
    `expected playhead keyframe in post-bridge segment at source t_sec=3.0s, got ${JSON.stringify(bridgeState.audio_clips[0].volume_keyframes)}`,
  );

  // Alt-click at 75% of post-bridge segment bar (source 2 + 0.75 * 4 = 5.0s)
  const clipBarsAfter = all(bridgeExp.audioTrack).filter((n) => n.classList?.contains('h3cet-audio-clip') && n.dataset?.audioSlot === 'audio4');
  clipBarsAfter[1].getBoundingClientRect = () => ({left: 0, top: 0, width: 400, height: 40});
  clipBarsAfter[1].dispatchEvent({
    type: 'pointerdown',
    altKey: true,
    button: 0,
    clientX: 300,
    clientY: 20,
    target: clipBarsAfter[1],
    stopPropagation() {},
    preventDefault() {},
  });
  assert.ok(
    bridgeState.audio_clips[0].volume_keyframes.some((k) => Math.abs(k.t_sec - 5.0) < 1e-3),
    `expected Alt-click at 75% of post-bridge segment to add t_sec=5.0s, got ${JSON.stringify(bridgeState.audio_clips[0].volume_keyframes)}`,
  );

  // 2. Reversed box-locked 4.0s clip: keyframe at t_sec=1.0 plays at output_t=3.0s (75% of bar)
  const revState = model.parseState(JSON.stringify({
    requires: ['box-audio-windows-1', 'clip-edits-1', model.AUDIO_MIX_FEATURE],
    boxes: [{id: 'b1', frames: 96, exact: true, reverse: true}],
    audio_clips: [
      {
        slot: 'audio4',
        title: 'Reversed Clip',
        file: {type: 'input', filename: 'rev.wav'},
        start: 0.0,
        source_start: 0.0,
        duration: 4.0,
        source_duration: 10.0,
        in_full_video: true,
        box_windows: {
          version: 1,
          placement: {start: 0, source_start: 0, duration: 4.0},
          by_box: {b1: {offset: 0, source_start: 0, duration: 4.0}},
        },
        volume_keyframes: [
          {t_sec: 1.0, gain_db: -24},
        ],
      },
    ],
  }));
  const {exp: revExp} = makeExpEditor(revState);
  const revBars = all(revExp.audioTrack).filter((n) => n.classList?.contains('h3cet-audio-clip') && n.dataset?.audioSlot === 'audio4');
  assert.equal(revBars.length, 1);
  const revKfNode = all(revBars[0]).find((n) => n.classList?.contains('h3ct-audio-kf-node'));
  assert.ok(revKfNode, 'reversed segment renders keyframe at t_sec=1.0');
  assert.equal(revKfNode.style.left, '75.00%', 'reversed t_sec=1.0 sits at 75% (output_t=3.0s)');

  // Playhead at frame 24 (output_t=1.0s) on reversed 4.0s clip maps to source t_sec=3.0s
  revExp.placePlayhead(24);
  assert.equal(revExp.addAudioKeyframeAtPlayhead('audio4'), true);
  assert.ok(
    revState.audio_clips[0].volume_keyframes.some((k) => Math.abs(k.t_sec - 3.0) < 1e-3),
    `expected playhead at output 1.0s on reversed 4.0s clip to add t_sec=3.0s, got ${JSON.stringify(revState.audio_clips[0].volume_keyframes)}`,
  );
});

test('AudioLanes inspector Source in (s) input shifts, prunes, and deletes volume_keyframes matching editAudioClip', () => {
  const {lanes, state} = makeEditor();
  const clip = state.audio_clips[0];
  clip.source_start = 1.0;
  clip.duration = 6.0;
  clip.source_duration = 20.0;
  model.setAudioClipMix(clip, {
    volume_keyframes: [
      {t_sec: 0.5, gain_db: -6},
      {t_sec: 3.0, gain_db: -18},
      {t_sec: 5.5, gain_db: -12},
    ],
  });
  lanes.render(240);
  const sourceInInput = all(lanes.settings).find((n) => n.tagName === 'INPUT' && n.getAttribute?.('aria-label') === 'Source in (s)');
  assert.ok(sourceInInput, 'Source in (s) input rendered');

  // Advance source_start from 1.0 -> 3.0 (delta = -2.0): 0.5 drops, 3.0 -> 1.0, 5.5 -> 3.5
  sourceInInput.value = '3';
  sourceInInput.dispatchEvent({type: 'change'});
  assert.equal(clip.source_start, 3.0);
  assert.deepEqual(clip.volume_keyframes, [
    {t_sec: 1, gain_db: -18},
    {t_sec: 3.5, gain_db: -12},
  ]);

  // Advance source_start from 3.0 -> 8.0 (delta = -5.0): all remaining keyframes drop -> volume_keyframes deleted
  sourceInInput.value = '8';
  sourceInInput.dispatchEvent({type: 'change'});
  assert.equal(clip.source_start, 8.0);
  assert.equal(Object.hasOwn(clip, 'volume_keyframes'), false, 'deletes volume_keyframes when all are pruned');
});

test('Audio Inspector + Add keyframe button and lane header +◆ button guard out-of-clip playhead, insert playhead keyframes, evaluate curve gain, and disable on read-only or max', async () => {
  const {editor, lanes, state} = makeEditor([
    {slot: 'audio4', title: 'Music', file: {type: 'input', filename: 'music.wav'}, start: 1.0, source_start: 0, duration: 4.0, source_duration: 12, in_full_video: true, gain_db: -4.5},
  ]);
  const clip = state.audio_clips[0];

  // Playhead at frame 0 (0s < clip.start 1.0s): + Add keyframe is disabled with tooltip and does not clamp to 0s
  editor.playheadFrame = 0;
  lanes.renderSettings();
  const addKfBtnBefore = all(lanes.settings).find((n) => n.classList?.contains('h3ct-audio-kf-add-btn'));
  assert.ok(addKfBtnBefore, 'Audio Inspector renders + Add keyframe button when kfCount === 0');
  assert.equal(addKfBtnBefore.textContent, '+ Add keyframe');
  assert.equal(addKfBtnBefore.disabled, true, '+ Add keyframe disabled when playhead is before clip.start');
  assert.match(addKfBtnBefore.title ?? '', /playhead inside/i, 'disabled + Add keyframe explains playhead must be inside clip');
  assert.equal(lanes.addKeyframeAtPlayhead('audio4'), false, 'out-of-clip playhead returns false without clamping');
  assert.equal(clip.volume_keyframes, undefined);

  // Move playhead inside clip (frame 24 -> 1.0s === clip.start): + Add keyframe enables
  editor.playheadFrame = 24;
  lanes.renderSettings();
  const addKfBtn0 = all(lanes.settings).find((n) => n.classList?.contains('h3ct-audio-kf-add-btn'));
  const hint0 = all(lanes.settings).find((n) => n.classList?.contains('h3ct-audio-mix-hint'));
  const clearBtn0 = all(lanes.settings).find((n) => n.tagName === 'BUTTON' && /^Clear \d+ kf$/.test(n.textContent ?? ''));
  const laneKfBtn0 = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-kf-add') && n.dataset.audioSlot === 'audio4');
  assert.equal(addKfBtn0.disabled, false);
  assert.ok(hint0 && /Alt\/Option-click curve/i.test(hint0.textContent), 'Audio Inspector shows Alt/Option-click curve hint');
  assert.equal(clearBtn0, undefined, 'Clear N kf button is hidden when kfCount === 0');
  assert.ok(laneKfBtn0, 'Compact lane header renders +◆ keyframe button');
  assert.equal(laneKfBtn0.disabled, false);
  assert.match(laneKfBtn0.getAttribute('aria-label') ?? '', /Add volume keyframe at playhead/i);

  // Clicking + Add keyframe at clip.start (1.0s -> local 0s) uses clip base gain_db (-4.5)
  addKfBtn0.fire('click', {stopPropagation() {}});
  assert.equal(clip.volume_keyframes.length, 1);
  assert.equal(clip.volume_keyframes[0].t_sec, 0);
  assert.equal(clip.volume_keyframes[0].gain_db, -4.5);
  assert.equal(editor.commits, 1);
  assert.equal(editor.undoSteps, 2, 'single undo step committed');

  // Clear 1 kf button now appears and gainBar is hidden, while clip tooltip still preserves Alt/Option-click hint
  const clearBtn1 = all(lanes.settings).find((n) => n.tagName === 'BUTTON' && n.textContent === 'Clear 1 kf');
  assert.ok(clearBtn1, 'Clear 1 kf button revealed after adding first keyframe');
  const clipEl = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-clip') && n.dataset.audioSlot === 'audio4');
  assert.match(clipEl?.title ?? '', /Alt\/Option-click curve/i, 'clip tooltip keeps Alt/Option-click curve discoverable');
  const gainBar1 = all(clipEl).find((n) => n.dataset?.mixHandle === 'gain');
  assert.equal(gainBar1?.hidden, true, 'flat gainBar hidden when keyframes exist');

  // Add second keyframe via lane header +◆ button inside clip
  model.setAudioClipMix(clip, {volume_keyframes: [{t_sec: 0, gain_db: -6}, {t_sec: 4, gain_db: 2}]});
  lanes.renderLanes(800);
  lanes.renderSettings();
  // Playhead at 3.0s (frame 72) => local 2.0s => midpoint between -6 dB and +2 dB => -2 dB!
  editor.playheadFrame = 72;
  const laneKfBtnLive = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-kf-add') && n.dataset.audioSlot === 'audio4');
  laneKfBtnLive.fire('click', {stopPropagation() {}});
  assert.equal(clip.volume_keyframes.length, 3);
  const midKf = clip.volume_keyframes.find((k) => Math.abs(k.t_sec - 2.0) < 1e-3);
  assert.ok(midKf, 'keyframe inserted at local playhead time 2.0s');
  assert.equal(midKf.gain_db, -2, 'uses evaluated curve gain (-2 dB) at playhead time');

  // Playhead past clip end (frame 240 -> 10s > 1+4=5s) disables + Add keyframe and does not clamp or add
  editor.playheadFrame = 240;
  lanes.renderSettings();
  const addKfBtnAfter = all(lanes.settings).find((n) => n.classList?.contains('h3ct-audio-kf-add-btn'));
  assert.equal(addKfBtnAfter.disabled, true, '+ Add keyframe disabled when playhead is past clip end');
  assert.match(addKfBtnAfter.title ?? '', /playhead inside/i);
  assert.equal(lanes.addKeyframeAtPlayhead('audio4'), false, 'playhead past clip end does not clamp or add');
  assert.equal(clip.volume_keyframes.length, 3);

  // Move playhead back inside clip before read-only / max checks
  editor.playheadFrame = 72;

  // Disabled when editor is read-only
  editor.readOnly = ['future-feature'];
  lanes.renderLanes(800);
  lanes.renderSettings();
  const addKfReadOnly = all(lanes.settings).find((n) => n.classList?.contains('h3ct-audio-kf-add-btn'));
  const laneKfReadOnly = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-kf-add'));
  assert.equal(addKfReadOnly.disabled, true, 'inspector + Add keyframe disabled when read-only');
  assert.equal(laneKfReadOnly.disabled, true, 'lane header +◆ disabled when read-only');
  const countBeforeRo = clip.volume_keyframes.length;
  assert.equal(lanes.addKeyframeAtPlayhead('audio4'), false);
  assert.equal(clip.volume_keyframes.length, countBeforeRo);

  // Disabled when clip reaches AUDIO_VOLUME_KEYFRAMES_MAX
  editor.readOnly = [];
  const maxKfs = Array.from({length: model.AUDIO_VOLUME_KEYFRAMES_MAX}, (_, i) => ({
    t_sec: Number(((i / model.AUDIO_VOLUME_KEYFRAMES_MAX) * 4).toFixed(3)),
    gain_db: 0,
  }));
  model.setAudioClipMix(clip, {volume_keyframes: maxKfs});
  lanes.renderLanes(800);
  lanes.renderSettings();
  const addKfAtMax = all(lanes.settings).find((n) => n.classList?.contains('h3ct-audio-kf-add-btn'));
  const laneKfAtMax = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-kf-add'));
  assert.equal(addKfAtMax.disabled, true, 'inspector + Add keyframe disabled at AUDIO_VOLUME_KEYFRAMES_MAX');
  assert.equal(laneKfAtMax.disabled, true, 'lane header +◆ disabled at AUDIO_VOLUME_KEYFRAMES_MAX');
  assert.equal(lanes.addKeyframeAtPlayhead('audio4'), false);

  // Clearing keyframes restores flat gainBar and re-enables both buttons
  const clearBtnMax = all(lanes.settings).find((n) => n.tagName === 'BUTTON' && n.textContent === `Clear ${model.AUDIO_VOLUME_KEYFRAMES_MAX} kf`);
  clearBtnMax.fire('click', {stopPropagation() {}});
  assert.equal(clip.volume_keyframes, undefined);
  const gainBarRestored = all(lanes.lanes).find((n) => n.dataset?.mixHandle === 'gain' && n.dataset.audioSlot === 'audio4');
  assert.equal(gainBarRestored?.hidden, false, 'flat gainBar restored when keyframe count returns to 0');
  const addKfReenabled = all(lanes.settings).find((n) => n.classList?.contains('h3ct-audio-kf-add-btn'));
  assert.equal(addKfReenabled.disabled, false);
});

test('AudioLanes.renderSettings preserves keyboard focus on + Add keyframe and falls back when Clear N kf disappears', () => {
  const {editor, lanes} = makeEditor([
    {
      slot: 'audio4',
      title: 'Score',
      file: {type: 'input', filename: 'score.wav'},
      start: 0,
      source_start: 0,
      duration: 4,
      source_duration: 10,
      in_full_video: true,
      gain_db: -2,
    },
  ]);
  lanes.selected = 'audio4';
  lanes.renderLanes(800);
  lanes.renderSettings();

  // Focus + Add keyframe and activate it -> rebuild preserves focus on the replacement + Add keyframe button
  const addBtn0 = all(lanes.settings).find((n) => n.classList?.contains('h3ct-audio-kf-add-btn'));
  assert.equal(addBtn0.dataset.handleKey, 'audio-settings-kf-add-audio4');
  addBtn0.focus();
  assert.equal(document.activeElement, addBtn0);
  editor.playheadFrame = 24;
  addBtn0.fire('click', {stopPropagation() {}});
  const addBtn1 = all(lanes.settings).find((n) => n.classList?.contains('h3ct-audio-kf-add-btn'));
  assert.notEqual(addBtn1, addBtn0, 'renderSettings rebuilt DOM');
  assert.equal(document.activeElement, addBtn1, 'focus stays on + Add keyframe after rebuild');

  // Focus Clear 1 kf and activate it -> Clear button disappears, focus falls back to + Add keyframe (not document.body)
  const clearBtn1 = all(lanes.settings).find((n) => n.dataset?.handleKey === 'audio-settings-kf-clear-audio4');
  assert.ok(clearBtn1, 'Clear 1 kf button has stable handleKey');
  clearBtn1.focus();
  assert.equal(document.activeElement, clearBtn1);
  clearBtn1.fire('click', {stopPropagation() {}});
  const addBtn2 = all(lanes.settings).find((n) => n.classList?.contains('h3ct-audio-kf-add-btn'));
  assert.equal(document.activeElement, addBtn2, 'focus falls back to + Add keyframe when Clear N kf disappears');
});

test('addKeyframeAtPlayhead maps box_windows clips via resolveWindows segSpanStart and ExpandedTimeline clips after inserted bridges', () => {
  // 1. box_windows clip bound only to box b2 (which starts at 96 frames = 4.0s), while raw clip.start is 0
  const {editor, lanes} = makeEditor([
    {
      slot: 'audio4',
      title: 'Bound Audio',
      file: {type: 'input', filename: 'bound.wav'},
      start: 0,
      source_start: 0,
      duration: 4,
      source_duration: 10,
      in_full_video: true,
      gain_db: -3,
      box_windows: {by_box: {b2: {offset: 0, source_start: 0, duration: 4}}},
    },
  ]);
  const clip = editor.state.audio_clips[0];
  lanes.selected = 'audio4';
  lanes.renderLanes(800);
  // Playhead at frame 120 (5.0s) => 1.0s into b2 (which starts at 4.0s), NOT 5.0s clamped to 4.0s!
  editor.playheadFrame = 120;
  assert.equal(lanes.addKeyframeAtPlayhead('audio4'), true);
  assert.equal(clip.volume_keyframes.length, 1);
  assert.ok(Math.abs(clip.volume_keyframes[0].t_sec - 1.0) < 1e-3, `expected t_sec=1.0s for box_windows clip, got ${clip.volume_keyframes[0].t_sec}`);

  // Explicit playheadFrame highlights the matching keyframe node even when editor.playheadFrame differs
  editor.playheadFrame = 96; // 0.0s local
  assert.equal(lanes.addKeyframeAtPlayhead('audio4', {playheadFrame: 144}), true); // 6.0s => 2.0s local
  const kfNodes = all(lanes.lanes).filter((n) => n.classList?.contains('h3ct-audio-kf-node') && n.dataset?.audioSlot === 'audio4');
  const highlighted = kfNodes.find((n) => n.classList?.contains('is-highlight'));
  assert.ok(highlighted, 'explicit playheadFrame highlights newly added keyframe node');
  const highlightedKf = clip.volume_keyframes[Number(highlighted.dataset.kfIndex)];
  assert.ok(Math.abs(highlightedKf.t_sec - 2.0) < 1e-3, `expected highlighted kf at 2.0s, got ${highlightedKf?.t_sec}`);

  // 2. Direct addAudioClipKeyframeAtPlayhead with explicit clipStartSec and maxDuration
  const directRes = addAudioClipKeyframeAtPlayhead(editor, 'audio4', {
    playheadFrame: 168, // 7.0s
    clipStartSec: 4.0,
    maxDuration: 4.0,
    onCommit: () => {},
  });
  assert.equal(directRes, true);
  assert.ok(clip.volume_keyframes.some((k) => Math.abs(k.t_sec - 3.0) < 1e-3), 'explicit clipStartSec maps 7.0s - 4.0s = 3.0s');

  // 3. ExpandedTimeline clip shifted after an inserted bridge (48 frames = 2.0s bridge before b2)
  const bridgeState = model.parseState(JSON.stringify({
    boxes: [
      {id: 'b1', frames: 96, exact: true},
      {id: 'b2', frames: 96, exact: true, cut: true},
    ],
    bridges: [
      {before: 'b2', mode: 'insert', frames: 48, kept: true},
    ],
    audio_clips: [
      {
        slot: 'audio1',
        title: 'After Bridge',
        file: {type: 'input', filename: 'after.wav'},
        start: 4.0, // raw start = 4.0s (frame 96), shifted by 2.0s bridge -> 6.0s in ExpandedTimeline!
        source_start: 0,
        duration: 4.0,
        source_duration: 10.0,
        in_full_video: true,
        gain_db: -1.5,
      },
    ],
  }));
  const expEditor = {
    state: bridgeState,
    playheadFrame: 0,
    readOnly: [],
    selected: 0,
    status: {ok: true, boxes: []},
    host: {
      connected: () => ({images: [], audios: [], videos: [], video_audios: []}),
      viewUrl,
      context: () => 39,
      undoStep: () => {},
      settings: () => ({width: 960, height: 540}),
    },
    commit() {
      exp.render();
    },
    promptDraftsReady: () => true,
  };
  const exp = new ExpandedTimeline(expEditor, {onClose: () => {}});
  exp.active = true;
  exp.render();
  // Position playhead at base frame 120 (5.0s base = 1.0s into b2).
  // After 2.0s (48-frame) inserted bridge before b2, output frame is 168 (7.0s) and shifted clipStartSec is 6.0s => local t_sec = 1.0s.
  exp.placePlayhead(120);
  assert.equal(exp.addAudioKeyframeAtPlayhead('audio1'), true);
  const expClip = bridgeState.audio_clips[0];
  assert.equal(expClip.volume_keyframes.length, 1);
  assert.ok(
    Math.abs(expClip.volume_keyframes[0].t_sec - 1.0) < 1e-3,
    `expected ExpandedTimeline shifted t_sec=1.0s after 2s bridge, got ${expClip.volume_keyframes[0].t_sec}`,
  );
  const expHighlighted = all(exp.audioTrack).find((n) => n.classList?.contains('h3ct-audio-kf-node') && n.classList?.contains('is-highlight'));
  assert.ok(expHighlighted, 'ExpandedTimeline highlights newly added keyframe node');

  // Verify null _playheadFrame falls through to editor.playheadFrame (not coerced to 0)
  expClip.volume_keyframes = [];
  exp._playheadFrame = null;
  expEditor.playheadFrame = 144; // base 6.0s -> output 8.0s -> local 2.0s
  assert.equal(exp.addAudioKeyframeAtPlayhead('audio1', {playheadFrame: null}), true);
  assert.ok(
    Math.abs(expClip.volume_keyframes[0].t_sec - 2.0) < 1e-3,
    `expected null playheadFrame to fall through to editor.playheadFrame (t_sec=2.0s), got ${expClip.volume_keyframes[0].t_sec}`,
  );

  // Verify AudioLanes.addKeyframeAtPlayhead delegates to ExpandedTimeline when active
  expClip.volume_keyframes = [];
  exp.placePlayhead(120);
  let delegated = null;
  const fakeExpandedEditor = {
    ...expEditor,
    expandedTimeline: {
      active: true,
      addAudioKeyframeAtPlayhead(slot, opts) {
        delegated = {slot, opts};
        return exp.addAudioKeyframeAtPlayhead(slot, opts);
      },
    },
  };
  const delegatedLanes = new AudioLanes(fakeExpandedEditor);
  assert.equal(delegatedLanes.addKeyframeAtPlayhead('audio1'), true);
  assert.equal(delegated?.slot, 'audio1', 'AudioLanes delegates to active ExpandedTimeline');
  assert.ok(
    Math.abs(expClip.volume_keyframes[0].t_sec - 1.0) < 1e-3,
    `expected delegated AudioLanes addKeyframeAtPlayhead to produce t_sec=1.0s, got ${expClip.volume_keyframes[0].t_sec}`,
  );

  // Verify _bridgeScrub inside an inserted bridge:
  // (a) a through_bridges clip plays during the bridge and maps to exact output frame within the bridge
  const spanState = model.parseState(JSON.stringify({
    boxes: [
      {id: 'b1', frames: 96, exact: true},
      {id: 'b2', frames: 96, exact: true, cut: true},
    ],
    bridges: [
      {before: 'b2', mode: 'insert', frames: 48, kept: true},
    ],
    audio_clips: [
      {
        slot: 'audio1',
        title: 'Spanning Bridge',
        file: {type: 'input', filename: 'span.wav'},
        start: 2.0, // starts at 2.0s before bridge
        source_start: 0,
        duration: 6.0,
        source_duration: 10.0,
        in_full_video: true,
        through_bridges: true,
        gain_db: 0,
      },
    ],
  }));
  const spanEditor = {
    ...expEditor,
    state: spanState,
    commit() { spanExp.render(); },
  };
  const spanExp = new ExpandedTimeline(spanEditor, {onClose: () => {}});
  spanExp.active = true;
  spanExp.render();
  // Scrubbing halfway (frac=0.5) through the 48-frame bridge starting at frame 96 => output frame 120 (5.0s) => local 5.0 - 2.0 = 3.0s
  spanExp._bridgeScrub = {before: 'b2', frac: 0.5};
  spanExp.placePlayhead(96);
  assert.equal(spanExp.addAudioKeyframeAtPlayhead('audio1'), true);
  assert.ok(
    Math.abs(spanState.audio_clips[0].volume_keyframes[0].t_sec - 3.0) < 1e-3,
    `expected bridge scrub midpoint to map to t_sec=3.0s, got ${spanState.audio_clips[0].volume_keyframes[0].t_sec}`,
  );
  spanExp.destroy();

  // Verify null clipStartSec and null playheadFrame in addAudioClipKeyframeAtPlayhead fall back cleanly
  const nullFallbackState = model.parseState(JSON.stringify({
    boxes: [{id: 'b1', frames: 120, exact: true}],
    audio_clips: [{
      slot: 'audio1',
      file: {type: 'input', filename: 'nf.wav'},
      start: 1.0,
      source_start: 0,
      duration: 4.0,
      source_duration: 10.0,
      gain_db: -2,
    }],
  }));
  const nullFallbackEditor = {
    state: nullFallbackState,
    playheadFrame: 72, // 3.0s
    readOnly: [],
    commit() {},
  };
  assert.equal(
    addAudioClipKeyframeAtPlayhead(nullFallbackEditor, 'audio1', {
      playheadFrame: null,
      clipStartSec: null,
      maxDuration: null,
    }),
    true,
  );
  assert.ok(
    Math.abs(nullFallbackState.audio_clips[0].volume_keyframes[0].t_sec - 2.0) < 1e-3,
    `expected null options to fall back to editor.playheadFrame (3s) - live.start (1s) = 2.0s, got ${nullFallbackState.audio_clips[0].volume_keyframes[0].t_sec}`,
  );
});

test('AudioLanes.render and repeated renderLanes use read-only hasDrafts() without invoking promptDraftsReady() or canLeave()', () => {
  const state = model.parseState(JSON.stringify({
    boxes: [{id: 'b1', frames: 120, exact: true}],
    audio_clips: [{
      slot: 'audio1',
      title: 'Score',
      file: {type: 'input', filename: 'score.wav'},
      start: 0,
      source_start: 0,
      duration: 5.0,
      source_duration: 10.0,
      in_full_video: true,
      gain_db: 0,
    }],
  }));
  let hasDraftsValue = false;
  let canLeaveCalls = 0;
  let promptDraftsReadyCalls = 0;
  const editor = {
    state,
    readOnly: [],
    playheadFrame: 48,
    promptForm: {
      hasDrafts: () => hasDraftsValue,
      canLeave: () => {
        canLeaveCalls += 1;
        return !hasDraftsValue;
      },
    },
    promptDraftsReady() {
      promptDraftsReadyCalls += 1;
      return this.promptForm.canLeave();
    },
    host: {
      connected: () => ({audios: []}),
      viewUrl: () => '',
      undoStep() {},
    },
    commit() {
      lanes.render(120);
    },
    inspect() {},
  };
  const lanes = new AudioLanes(editor);

  // Initial render and repeated unchanged redraws must never invoke promptDraftsReady() / canLeave()
  lanes.render(120);
  const firstKfBtn = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-kf-add'));
  assert.ok(firstKfBtn, 'renders +◆ button on initial render');
  assert.equal(firstKfBtn.disabled, false, '+◆ button enabled when hasDrafts() is false');
  assert.equal(canLeaveCalls, 0, 'initial render must not call promptForm.canLeave()');
  assert.equal(promptDraftsReadyCalls, 0, 'initial render must not call promptDraftsReady()');

  lanes.renderLanes();
  lanes.render(120);
  lanes.render(120);
  const sameKfBtn = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-kf-add'));
  assert.equal(sameKfBtn, firstKfBtn, 'unchanged repeated renders hit renderLanes cache key');
  assert.equal(canLeaveCalls, 0, 'repeated unchanged renders must not call promptForm.canLeave()');
  assert.equal(promptDraftsReadyCalls, 0, 'repeated unchanged renders must not call promptDraftsReady()');

  // Toggling promptForm.hasDrafts() updates render cache key and disabled state without calling canLeave()
  hasDraftsValue = true;
  lanes.render(120);
  const disabledLaneKfBtn = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-kf-add'));
  const disabledInspectorAddBtn = all(lanes.settings).find((n) => n.classList?.contains('h3ct-audio-kf-add-btn'));
  assert.equal(disabledLaneKfBtn?.disabled, true, '+◆ lane button disables when hasDrafts() is true');
  assert.equal(disabledInspectorAddBtn?.disabled, true, '+ Add keyframe inspector button disables when hasDrafts() is true');
  assert.equal(canLeaveCalls, 0, 'hasDrafts() transition must not call promptForm.canLeave()');
  assert.equal(promptDraftsReadyCalls, 0, 'hasDrafts() transition must not call promptDraftsReady()');

  // Toggling hasDrafts() back to false re-enables controls without calling canLeave()
  hasDraftsValue = false;
  lanes.render(120);
  const reenabledLaneKfBtn = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-kf-add'));
  const reenabledInspectorAddBtn = all(lanes.settings).find((n) => n.classList?.contains('h3ct-audio-kf-add-btn'));
  assert.equal(reenabledLaneKfBtn?.disabled, false, '+◆ lane button re-enables when hasDrafts() returns to false');
  assert.equal(reenabledInspectorAddBtn?.disabled, false, '+ Add keyframe inspector button re-enables when hasDrafts() returns to false');
  assert.equal(canLeaveCalls, 0, 're-enabling render must not call promptForm.canLeave()');
  assert.equal(promptDraftsReadyCalls, 0, 're-enabling render must not call promptDraftsReady()');

  // Mutations still run promptDraftsReady()
  assert.equal(lanes.addKeyframeAtPlayhead('audio1'), true);
  assert.ok(promptDraftsReadyCalls >= 1, 'mutation runs promptDraftsReady()');
  assert.ok(canLeaveCalls >= 1, 'mutation runs promptForm.canLeave()');
  assert.equal(state.audio_clips[0].volume_keyframes.length, 1);

  // Subsequent repeated renders after mutation still never call promptDraftsReady() / canLeave()
  const callsAfterMutation = canLeaveCalls;
  const readyCallsAfterMutation = promptDraftsReadyCalls;
  lanes.render(120);
  lanes.renderLanes();
  assert.equal(canLeaveCalls, callsAfterMutation, 'post-mutation renders must not call promptForm.canLeave()');
  assert.equal(promptDraftsReadyCalls, readyCallsAfterMutation, 'post-mutation renders must not call promptDraftsReady()');
});

test('Compact AudioLanes maps box_windows mix overlays and playhead keyframes in clip-elapsed source time (gap, reversed, frozen, non-continuous adjacency)', () => {
  const makeCompact = (stateJson) => {
    const state = model.parseState(JSON.stringify(stateJson));
    let lanes = null;
    const editor = {
      state,
      selected: 0,
      playheadFrame: 0,
      readOnly: [],
      host: {
        connected: () => ({audios: []}),
        context: () => 0,
        viewUrl,
        undoStep() {},
        confirmAudioUnlock: async () => true,
      },
      commit() {
        lanes?.renderLanes(800);
        lanes?.renderSettings();
      },
      inspect() {},
      inspectClip() {},
    };
    lanes = new AudioLanes(editor);
    lanes.span = model.totalFrames(state);
    lanes.renderLanes(800);
    lanes.renderSettings();
    return {editor, lanes, state};
  };

  // 1. Multi-segment box_windows with a silent unmapped box in between:
  //    b1 [output 0..2s, source 0..2s], b2 [output 2..4s, silent], b3 [output 4..8s, source 2..6s].
  //    Recording duration=6.0s, keyframes at t_sec=0.0 and t_sec=4.0.
  //    t_sec=4.0 must render at 50.00% of b3 (source 2..6s), NOT 0% (output offset 4s).
  const {editor: gapEd, lanes: gapLanes, state: gapState} = makeCompact({
    requires: ['box-audio-windows-1', model.AUDIO_MIX_FEATURE],
    boxes: [
      {id: 'b1', frames: 48, exact: true},
      {id: 'b2', frames: 48, exact: true, cut: true},
      {id: 'b3', frames: 96, exact: true, cut: true},
    ],
    audio_clips: [
      {
        slot: 'audio4',
        title: 'Gap Split',
        file: {type: 'input', filename: 'gap.wav'},
        start: 0.0,
        source_start: 0.0,
        duration: 6.0,
        source_duration: 10.0,
        in_full_video: true,
        box_windows: {
          version: 1,
          placement: {start: 0, source_start: 0, duration: 6.0},
          by_box: {
            b1: {offset: 0, source_start: 0, duration: 2.0},
            b3: {offset: 0, source_start: 2.0, duration: 4.0},
          },
        },
        volume_keyframes: [
          {t_sec: 0.0, gain_db: 0},
          {t_sec: 4.0, gain_db: -24},
        ],
      },
    ],
  });
  const gapBars = all(gapLanes.lanes).filter((n) => n.classList?.contains('h3ct-audio-clip') && n.dataset?.audioSlot === 'audio4');
  assert.equal(gapBars.length, 2, 'renders 2 segment bars across gap');
  const b3KfNode = all(gapBars[1]).find((n) => n.classList?.contains('h3ct-audio-kf-node'));
  assert.ok(b3KfNode, 'b3 segment renders keyframe at t_sec=4.0');
  assert.equal(b3KfNode.style.left, '50.00%', 't_sec=4.0 sits at 50.00% of b3 [source 2..6s]');

  // Playhead at frame 120 (output 5.0s = 1.0s into b3 -> source 3.0s)
  gapEd.playheadFrame = 120;
  assert.equal(gapLanes.addKeyframeAtPlayhead('audio4'), true);
  assert.ok(
    gapState.audio_clips[0].volume_keyframes.some((k) => Math.abs(k.t_sec - 3.0) < 1e-3),
    `expected Compact AudioLanes playhead keyframe in b3 at source t_sec=3.0s, got ${JSON.stringify(gapState.audio_clips[0].volume_keyframes)}`,
  );
  const gapHighlighted = all(gapLanes.lanes).find((n) => n.classList?.contains('h3ct-audio-kf-node') && n.classList?.contains('is-highlight'));
  assert.ok(gapHighlighted, 'highlights newly inserted keyframe node in Compact AudioLanes');

  // Alt-click at 75% of b3 bar (source 2.0 + 0.75 * 4.0 = 5.0s)
  const gapBarsAfter = all(gapLanes.lanes).filter((n) => n.classList?.contains('h3ct-audio-clip') && n.dataset?.audioSlot === 'audio4');
  gapBarsAfter[1].getBoundingClientRect = () => ({left: 0, top: 0, width: 400, height: 40});
  gapBarsAfter[1].dispatchEvent({
    type: 'pointerdown',
    altKey: true,
    button: 0,
    clientX: 300,
    clientY: 20,
    target: gapBarsAfter[1],
    stopPropagation() {},
    preventDefault() {},
  });
  assert.ok(
    gapState.audio_clips[0].volume_keyframes.some((k) => Math.abs(k.t_sec - 5.0) < 1e-3),
    `expected Alt-click at 75% of b3 to add t_sec=5.0s, got ${JSON.stringify(gapState.audio_clips[0].volume_keyframes)}`,
  );

  // 2. Reversed non-frozen box_windows clip (4.0s): t_sec=1.0 renders at 75.00%, playhead 1.0s inserts t_sec=3.0s
  const {editor: revEd, lanes: revLanes, state: revState} = makeCompact({
    requires: ['box-audio-windows-1', 'clip-edits-1', model.AUDIO_MIX_FEATURE],
    boxes: [{id: 'b1', frames: 96, exact: true, reverse: true}],
    audio_clips: [
      {
        slot: 'audio4',
        title: 'Reversed Compact',
        file: {type: 'input', filename: 'rev.wav'},
        start: 0.0,
        source_start: 0.0,
        duration: 4.0,
        source_duration: 10.0,
        in_full_video: true,
        box_windows: {
          version: 1,
          placement: {start: 0, source_start: 0, duration: 4.0},
          by_box: {b1: {offset: 0, source_start: 0, duration: 4.0}},
        },
        volume_keyframes: [{t_sec: 1.0, gain_db: -24}],
      },
    ],
  });
  const revBars = all(revLanes.lanes).filter((n) => n.classList?.contains('h3ct-audio-clip') && n.dataset?.audioSlot === 'audio4');
  assert.equal(revBars.length, 1);
  const revKfNode = all(revBars[0]).find((n) => n.classList?.contains('h3ct-audio-kf-node'));
  assert.equal(revKfNode?.style.left, '75.00%', 'reversed box_windows renders t_sec=1.0 at 75.00%');
  revEd.playheadFrame = 24; // 1.0s output -> 3.0s source on reversed 4.0s clip
  assert.equal(revLanes.addKeyframeAtPlayhead('audio4'), true);
  assert.ok(
    revState.audio_clips[0].volume_keyframes.some((k) => Math.abs(k.t_sec - 3.0) < 1e-3),
    `expected playhead at 1.0s on reversed box to add t_sec=3.0s, got ${JSON.stringify(revState.audio_clips[0].volume_keyframes)}`,
  );

  // 3. Frozen box with reverse=true is excluded from reversal: t_sec=1.0 stays at 25.00%, playhead 1.0s inserts 1.0s
  const {editor: frzEd, lanes: frzLanes, state: frzState} = makeCompact({
    requires: ['box-audio-windows-1', 'clip-edits-1', model.AUDIO_MIX_FEATURE],
    boxes: [{id: 'b1', frames: 96, exact: true, freeze: {source_take: 'take1', source_frame: 0, frames: 96}}],
    audio_clips: [
      {
        slot: 'audio4',
        title: 'Frozen Compact',
        file: {type: 'input', filename: 'frz.wav'},
        start: 0.0,
        source_start: 0.0,
        duration: 4.0,
        source_duration: 10.0,
        in_full_video: true,
        box_windows: {
          version: 1,
          placement: {start: 0, source_start: 0, duration: 4.0},
          by_box: {b1: {offset: 0, source_start: 0, duration: 4.0}},
        },
        volume_keyframes: [{t_sec: 1.0, gain_db: -18}],
      },
    ],
  });
  // Even if reverse: true is present alongside freeze on the box, AudioLanes must exclude frozen boxes from reversal
  frzState.boxes[0].reverse = true;
  frzLanes.renderLanes(800);
  const frzBars = all(frzLanes.lanes).filter((n) => n.classList?.contains('h3ct-audio-clip') && n.dataset?.audioSlot === 'audio4');
  const frzKfNode = all(frzBars[0]).find((n) => n.classList?.contains('h3ct-audio-kf-node'));
  assert.equal(frzKfNode?.style.left, '25.00%', 'frozen box excludes reverse so t_sec=1.0 stays at 25.00%');
  // Playhead at existing t_sec=1.0 deduplicates (does not stack), while 1.5s maps forward (not reversed 2.5s)
  frzEd.playheadFrame = 24;
  assert.equal(frzLanes.addKeyframeAtPlayhead('audio4'), false, 'coincident t_sec=1.0 deduplicates');
  frzEd.playheadFrame = 36;
  assert.equal(frzLanes.addKeyframeAtPlayhead('audio4'), true);
  assert.ok(
    frzState.audio_clips[0].volume_keyframes.some((k) => Math.abs(k.t_sec - 1.5) < 1e-3),
    `expected frozen box playhead at 1.5s to map forward to t_sec=1.5s, got ${JSON.stringify(frzState.audio_clips[0].volume_keyframes)}`,
  );

  // 4. Output-adjacent but source-discontinuous segments must NOT suppress boundary keyframe via touchesPrevSegment
  const {lanes: discLanes} = makeCompact({
    requires: ['box-audio-windows-1', model.AUDIO_MIX_FEATURE],
    boxes: [
      {id: 'b1', frames: 48, exact: true},
      {id: 'b2', frames: 48, exact: true, cut: true},
    ],
    audio_clips: [
      {
        slot: 'audio4',
        title: 'Discontinuous Adj',
        file: {type: 'input', filename: 'disc.wav'},
        start: 0.0,
        source_start: 0.0,
        duration: 5.0,
        source_duration: 10.0,
        in_full_video: true,
        box_windows: {
          version: 1,
          placement: {start: 0, source_start: 0, duration: 5.0},
          by_box: {
            b1: {offset: 0, source_start: 0, duration: 2.0},
            b2: {offset: 0, source_start: 3.0, duration: 2.0},
          },
        },
        volume_keyframes: [{t_sec: 3.0, gain_db: -12}],
      },
    ],
  });
  const discBars = all(discLanes.lanes).filter((n) => n.classList?.contains('h3ct-audio-clip') && n.dataset?.audioSlot === 'audio4');
  assert.equal(discBars.length, 2);
  const b2LeftEdgeKf = all(discBars[1]).find((n) => n.classList?.contains('h3ct-audio-kf-node'));
  assert.ok(b2LeftEdgeKf, 'source-discontinuous adjacent segment still renders its left-edge keyframe at t_sec=3.0');
  assert.equal(b2LeftEdgeKf.style.left, '0.00%');
});

test('AudioLanes Shift-drag (mode === source) rebases, prunes, and deletes volume_keyframes matching Source in (s)', () => {
  const {lanes, state} = makeEditor();
  const clip = state.audio_clips[0];
  clip.source_start = 1.0;
  clip.duration = 6.0;
  clip.source_duration = 20.0;
  model.setAudioClipMix(clip, {
    volume_keyframes: [
      {t_sec: 0.5, gain_db: -6},
      {t_sec: 3.0, gain_db: -18},
      {t_sec: 5.5, gain_db: -12},
    ],
  });
  lanes.span = 192; // 8.0s
  lanes.laneTrackWidth = () => 192; // 1 px = 1 frame (24 px = 1.0s)
  lanes.renderLanes(192);

  const shiftDragClip = (deltaPx) => {
    const item = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-clip') && n.dataset?.audioSlot === 'audio4');
    assert.ok(item, 'audio clip bar rendered');
    item.dispatchEvent({
      type: 'pointerdown',
      button: 0,
      pointerId: 1,
      pointerType: 'mouse',
      shiftKey: true,
      clientX: 10,
      clientY: 10,
      target: item,
      currentTarget: item,
      stopPropagation() {},
      preventDefault() {},
    });
    lanes.root.dispatchEvent({
      type: 'pointermove',
      pointerId: 1,
      clientX: 10 + deltaPx,
      clientY: 10,
      preventDefault() {},
    });
    lanes.root.dispatchEvent({
      type: 'pointerup',
      pointerId: 1,
      clientX: 10 + deltaPx,
      clientY: 10,
      preventDefault() {},
    });
  };

  // Shift-drag +48px (+48 frames = +2.0s -> source_start 1.0 -> 3.0, delta = -2.0):
  // 0.5 drops, 3.0 -> 1.0, 5.5 -> 3.5
  shiftDragClip(48);
  assert.equal(clip.source_start, 3.0);
  assert.deepEqual(clip.volume_keyframes, [
    {t_sec: 1, gain_db: -18},
    {t_sec: 3.5, gain_db: -12},
  ]);

  // Shift-drag +120px (+120 frames = +5.0s -> source_start 3.0 -> 8.0, delta = -5.0):
  // all remaining keyframes drop -> volume_keyframes deleted
  shiftDragClip(120);
  assert.equal(clip.source_start, 8.0);
  assert.equal(Object.hasOwn(clip, 'volume_keyframes'), false, 'deletes volume_keyframes when Shift-drag prunes all keyframes');
});

test('ExpandedTimeline Shift-drag (mode === source) rebases, prunes, and deletes volume_keyframes via setAudioClipSourceStart', () => {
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
  const state = model.parseState(JSON.stringify({
    boxes: [{id: 'b1', frames: 192, exact: true}], // 8.0s
    audio_clips: [
      {
        slot: 'audio4',
        title: 'Expanded Slip',
        file: {type: 'input', filename: 'slip.wav'},
        start: 0.0,
        source_start: 1.0,
        duration: 6.0,
        source_duration: 20.0,
        in_full_video: true,
        volume_keyframes: [
          {t_sec: 0.5, gain_db: -6},
          {t_sec: 3.0, gain_db: -18},
          {t_sec: 5.5, gain_db: -12},
        ],
      },
    ],
  }));
  let commits = 0;
  const ed = {
    state,
    playheadFrame: 0,
    readOnly: [],
    selected: 0,
    status: {ok: true, boxes: []},
    host: {
      connected: () => ({images: [], audios: [], videos: [], video_audios: []}),
      viewUrl,
      context: () => 39,
      undoStep: () => {},
      settings: () => ({width: 960, height: 540}),
    },
    commit() { commits += 1; exp.render(); },
    promptDraftsReady: () => true,
  };
  const exp = new ExpandedTimeline(ed, {onClose: () => {}});
  try {
    exp.active = true;
    exp.render();
    const clip = state.audio_clips[0];

    const shiftDragFrames = (deltaFrames) => {
      const bar = all(exp.audioTrack).find((n) => n.classList?.contains('h3cet-audio-clip') && n.dataset?.audioSlot === 'audio4');
      assert.ok(bar, 'expanded audio clip bar rendered');
      const pxPerFrame = Math.max(0.2, exp._layout.contentW / Math.max(1, exp._spans.totalFrames || 1));
      const deltaPx = Math.round(deltaFrames * pxPerFrame);
      bar.dispatchEvent({
        type: 'pointerdown',
        button: 0,
        pointerId: 41,
        pointerType: 'mouse',
        shiftKey: true,
        clientX: 10,
        clientY: 10,
        target: bar,
        currentTarget: bar,
        stopPropagation() {},
        preventDefault() {},
      });
      globalThis.window.dispatchEvent({
        type: 'pointermove',
        pointerId: 41,
        clientX: 10 + deltaPx,
        clientY: 10,
        preventDefault() {},
      });
      globalThis.window.dispatchEvent({
        type: 'pointerup',
        pointerId: 41,
        clientX: 10 + deltaPx,
        clientY: 10,
        preventDefault() {},
      });
    };

    // Shift-drag +48 frames (+2.0s -> source_start 1.0 -> 3.0, delta = -2.0):
    // 0.5 drops, 3.0 -> 1.0, 5.5 -> 3.5
    shiftDragFrames(48);
    assert.equal(commits, 1, 'commits ExpandedTimeline Shift-drag');
    assert.ok(Math.abs(clip.source_start - 3.0) < 1e-6, `expected source_start=3.0, got ${clip.source_start}`);
    assert.deepEqual(clip.volume_keyframes, [
      {t_sec: 1, gain_db: -18},
      {t_sec: 3.5, gain_db: -12},
    ]);

    // Shift-drag +120 frames (+5.0s -> source_start 3.0 -> 8.0, delta = -5.0):
    // all remaining keyframes drop -> volume_keyframes deleted
    shiftDragFrames(120);
    assert.equal(commits, 2, 'commits second ExpandedTimeline Shift-drag');
    assert.ok(Math.abs(clip.source_start - 8.0) < 1e-6, `expected source_start=8.0, got ${clip.source_start}`);
    assert.equal(Object.hasOwn(clip, 'volume_keyframes'), false, 'deletes volume_keyframes when ExpandedTimeline Shift-drag prunes all keyframes');
  } finally {
    exp.destroy();
    globalThis.window.addEventListener = prevWinAdd;
    globalThis.window.removeEventListener = prevWinRemove;
    globalThis.window.dispatchEvent = prevWinDispatch;
  }
});

test('Audio Settings disables Gain (dB) with "Controlled by keyframes" hint when keyframes exist and re-enables on Clear N kf', () => {
  const {editor, lanes, state} = makeEditor([
    {
      slot: 'audio4',
      title: 'Music',
      file: {type: 'input', filename: 'music.wav'},
      start: 0,
      source_start: 0,
      duration: 6,
      source_duration: 10,
      in_full_video: true,
      gain_db: -3,
    },
  ]);
  const clip = state.audio_clips[0];
  lanes.selected = 'audio4';
  lanes.renderSettings();

  // Without keyframes: Gain (dB) is enabled and no "Controlled by keyframes" hint
  const gainInput0 = all(lanes.settings).find((n) => n.dataset?.mixInput === 'gain_db');
  const kfHint0 = all(lanes.settings).find((n) => n.classList?.contains('h3ct-audio-gain-kf-hint'));
  assert.ok(gainInput0, 'Gain (dB) input rendered');
  assert.equal(gainInput0.disabled, false, 'Gain (dB) enabled when volume_keyframes is empty');
  assert.equal(kfHint0, undefined, 'no Controlled by keyframes hint when volume_keyframes is empty');

  // Add a volume keyframe -> Gain (dB) disables with hint and ignores programmatic change events
  editor.playheadFrame = 48; // 2.0s
  assert.equal(lanes.addKeyframeAtPlayhead('audio4'), true);
  const commitsBefore = editor.commits;
  const undoStepsBefore = editor.undoSteps;
  const gainInput1 = all(lanes.settings).find((n) => n.dataset?.mixInput === 'gain_db');
  const kfHint1 = all(lanes.settings).find((n) => n.classList?.contains('h3ct-audio-gain-kf-hint'));
  assert.equal(gainInput1.disabled, true, 'Gain (dB) disabled when volume_keyframes is non-empty');
  assert.ok(kfHint1 && kfHint1.textContent === 'Controlled by keyframes', 'renders "Controlled by keyframes" hint');

  gainInput1.value = '12';
  gainInput1.dispatchEvent({type: 'change'});
  assert.equal(clip.gain_db, -3, 'static gain_db unchanged while keyframes exist');
  assert.equal(editor.commits, commitsBefore, 'no commit on blocked Gain (dB) change');
  assert.equal(editor.undoSteps, undoStepsBefore, 'no silent undo step on blocked Gain (dB) change');

  // Clear all keyframes -> Gain (dB) re-enables and hint disappears
  const clearBtn = all(lanes.settings).find((n) => n.dataset?.handleKey === 'audio-settings-kf-clear-audio4');
  assert.ok(clearBtn, 'Clear 1 kf button rendered');
  clearBtn.fire('click', {stopPropagation() {}});
  const gainInput2 = all(lanes.settings).find((n) => n.dataset?.mixInput === 'gain_db');
  const kfHint2 = all(lanes.settings).find((n) => n.classList?.contains('h3ct-audio-gain-kf-hint'));
  assert.equal(gainInput2.disabled, false, 'Gain (dB) re-enabled after clearing keyframes');
  assert.equal(kfHint2, undefined, 'Controlled by keyframes hint removed after clearing keyframes');
});

test('normalizeVolumeKeyframes deduplicates coincident timestamps within 1e-4s keeping the last entry', () => {
  const result = model.normalizeVolumeKeyframes([
    {t_sec: 1.0, gain_db: -6},
    {t_sec: 1.00004, gain_db: -2},
    {t_sec: 1.0001, gain_db: 3},
    {t_sec: 2.0001, gain_db: -9},
    {t_sec: 2.0, gain_db: -1},
    {t_sec: 2.001, gain_db: 4},
  ], 10);
  assert.deepEqual(result, [
    {t_sec: 1.0001, gain_db: 3},
    {t_sec: 2, gain_db: -1},
    {t_sec: 2.001, gain_db: 4},
  ]);
});

test('repeated addAudioClipKeyframeAtPlayhead and addAudioClipKeyframe deduplicate within 1e-4s, highlight existing node, and commit only one undo step', () => {
  const {editor, lanes, state} = makeEditor([
    {
      slot: 'audio4',
      title: 'Score',
      file: {type: 'input', filename: 'score.wav'},
      start: 0,
      source_start: 0,
      duration: 6,
      source_duration: 10,
      in_full_video: true,
      gain_db: -6,
    },
  ]);
  const clip = state.audio_clips[0];
  lanes.selected = 'audio4';
  lanes.renderLanes(800);
  lanes.renderSettings();
  editor.playheadFrame = 48; // 2.0s

  assert.equal(addAudioClipKeyframeAtPlayhead(editor, 'audio4', {highlightContainer: lanes.lanes}), true);
  assert.equal(clip.volume_keyframes.length, 1);
  assert.equal(editor.commits, 1);
  assert.equal(editor.undoSteps, 2);

  // Clear highlight class, then call twice more at the same playhead frame
  const existingNode = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-kf-node') && n.dataset?.audioSlot === 'audio4');
  assert.ok(existingNode, 'keyframe diamond node rendered');
  existingNode.classList.remove('is-highlight');

  assert.equal(addAudioClipKeyframeAtPlayhead(editor, 'audio4', {highlightContainer: lanes.lanes}), false);
  assert.equal(addAudioClipKeyframeAtPlayhead(editor, 'audio4', {highlightContainer: lanes.lanes}), false);
  assert.equal(clip.volume_keyframes.length, 1, 'three calls at same playhead produce exactly one keyframe');
  assert.equal(editor.commits, 1, 'duplicate calls do not commit');
  assert.equal(editor.undoSteps, 2, 'duplicate calls do not push extra undo steps');
  assert.equal(existingNode.classList.contains('is-highlight'), true, 'duplicate call highlights existing diamond node');

  // Direct addAudioClipKeyframe within 1e-4s also deduplicates
  existingNode.classList.remove('is-highlight');
  assert.equal(addAudioClipKeyframe(editor, 'audio4', 2.00005, 0, {highlightContainer: lanes.lanes}), false);
  assert.equal(clip.volume_keyframes.length, 1);
  assert.equal(existingNode.classList.contains('is-highlight'), true);
});

test('addAudioClipKeyframeAtPlayhead rejects out-of-clip playhead without clamping and AudioLanes.syncPlayheadState toggles button live', () => {
  const {editor, lanes, state} = makeEditor([
    {
      slot: 'audio4',
      title: 'Clip Span',
      file: {type: 'input', filename: 'span.wav'},
      start: 2.0,
      source_start: 0,
      duration: 3.0, // [2.0s .. 5.0s]
      source_duration: 10,
      in_full_video: true,
      gain_db: -4,
    },
  ]);
  const clip = state.audio_clips[0];
  lanes.selected = 'audio4';
  editor.playheadFrame = 0; // 0.0s < 2.0s
  lanes.renderSettings();

  const btn = all(lanes.settings).find((n) => n.classList?.contains('h3ct-audio-kf-add-btn'));
  assert.equal(btn.disabled, true, 'disabled when playhead is before clip start');
  assert.equal(addAudioClipKeyframeAtPlayhead(editor, 'audio4', {playheadFrame: 0}), false);
  assert.equal(addAudioClipKeyframeAtPlayhead(editor, 'audio4', {playheadFrame: 168}), false); // 7.0s > 5.0s
  assert.equal(clip.volume_keyframes, undefined, 'does not clamp to 0 or clipDur');

  // Moving playhead inside clip via syncPlayheadState enables button in-place
  editor.playheadFrame = 72; // 3.0s inside [2.0s .. 5.0s]
  lanes.syncPlayheadState();
  assert.equal(btn.disabled, false, 'syncPlayheadState enables + Add keyframe when playhead enters clip');

  // Moving playhead past clip end disables button in-place again
  editor.playheadFrame = 144; // 6.0s > 5.0s
  lanes.syncPlayheadState();
  assert.equal(btn.disabled, true, 'syncPlayheadState disables + Add keyframe when playhead leaves clip');
  assert.match(btn.title ?? '', /playhead inside/i);
});

test('baseFrameToOutputFrame and Compact Timeline match ExpandedTimeline playhead keyframe timestamps after kept join bridges', () => {
  const makeBridgeState = (extraClip = {}) => model.parseState(JSON.stringify({
    boxes: [
      {id: 'b1', frames: 96, exact: true},
      {id: 'b2', frames: 96, exact: true, cut: true},
    ],
    bridges: [
      {before: 'b2', mode: 'insert', frames: 48, kept: true},
    ],
    audio_clips: [
      {
        slot: 'audio1',
        title: 'After Bridge',
        file: {type: 'input', filename: 'after.wav'},
        start: 4.0,
        source_start: 0,
        duration: 4.0,
        source_duration: 10.0,
        in_full_video: true,
        gain_db: -2,
        ...extraClip,
      },
    ],
  }));

  // 1. Direct model.baseFrameToOutputFrame check
  const s0 = makeBridgeState();
  assert.equal(model.baseFrameToOutputFrame(s0, 48), 48, 'before bridge unchanged');
  assert.equal(model.baseFrameToOutputFrame(s0, 96), 144, 'at bridge boundary shifts by 48 frames');
  assert.equal(model.baseFrameToOutputFrame(s0, 120), 168, 'after bridge shifts by 48 frames');

  // 2. Compare Compact Timeline (AudioLanes) vs ExpandedTimeline at baseFrame 120 (5.0s base -> 7.0s output -> 1.0s local)
  const compactState = makeBridgeState();
  const compactEditor = {
    state: compactState,
    playheadFrame: 120,
    readOnly: [],
    selected: 0,
    host: {
      connected: () => ({images: [], audios: [], videos: [], video_audios: []}),
      viewUrl,
      context: () => 39,
      undoStep: () => {},
    },
    commit() { compactLanes.renderLanes(800); compactLanes.renderSettings(); },
    inspect() {},
    inspectClip() {},
  };
  const compactLanes = new AudioLanes(compactEditor);
  compactLanes.span = model.totalFrames(compactState);
  compactLanes.renderLanes(800);
  compactLanes.renderSettings();

  const expState = makeBridgeState();
  const expEditor = {
    state: expState,
    playheadFrame: 120,
    readOnly: [],
    selected: 0,
    status: {ok: true, boxes: []},
    host: {
      connected: () => ({images: [], audios: [], videos: [], video_audios: []}),
      viewUrl,
      context: () => 39,
      undoStep: () => {},
      settings: () => ({width: 960, height: 540}),
    },
    commit() { exp.render(); },
    promptDraftsReady: () => true,
  };
  const exp = new ExpandedTimeline(expEditor, {onClose: () => {}});
  exp.active = true;
  exp.render();
  exp.placePlayhead(120);

  assert.equal(compactLanes.addKeyframeAtPlayhead('audio1'), true);
  assert.equal(exp.addAudioKeyframeAtPlayhead('audio1'), true);
  assert.equal(
    compactState.audio_clips[0].volume_keyframes[0].t_sec,
    expState.audio_clips[0].volume_keyframes[0].t_sec,
    'Compact Timeline and Expanded Timeline produce identical t_sec after kept join bridge',
  );
  assert.ok(Math.abs(compactState.audio_clips[0].volume_keyframes[0].t_sec - 1.0) < 1e-3);

  // 3. Also verify a clip spanning across the bridge (start=2.0, duration=6.0) at baseFrame 120 -> output 7.0s -> t_sec=3.0s
  const spanCompactState = makeBridgeState({start: 2.0, duration: 6.0});
  compactEditor.state = spanCompactState;
  compactLanes.renderLanes(800);
  compactLanes.renderSettings();

  const spanExpState = makeBridgeState({start: 2.0, duration: 6.0});
  expEditor.state = spanExpState;
  exp.render();
  exp.placePlayhead(120);

  assert.equal(compactLanes.addKeyframeAtPlayhead('audio1'), true);
  assert.equal(exp.addAudioKeyframeAtPlayhead('audio1'), true);
  assert.equal(
    spanCompactState.audio_clips[0].volume_keyframes[0].t_sec,
    spanExpState.audio_clips[0].volume_keyframes[0].t_sec,
    'Compact and Expanded produce identical t_sec for a clip spanning a kept join bridge',
  );
  assert.ok(Math.abs(spanCompactState.audio_clips[0].volume_keyframes[0].t_sec - 3.0) < 1e-3);
  exp.destroy();
});

test('PR #787 review: segment gaps (inserted bridge gap, box_windows silence gap, empty segments) report inRange: false and disable keyframe buttons', () => {
  // (a) Direct resolveAudioKeyframeLocalSec: empty segments array is out-of-range
  const dummyClip = {start: 0, duration: 6, source_start: 0};
  assert.equal(
    resolveAudioKeyframeLocalSec(dummyClip, {playheadFrame: 24, clipStartSec: 0, maxDuration: 6, segments: []}).inRange,
    false,
    'explicitly empty segments array must report inRange: false',
  );

  // (b) Inserted-bridge gap (non-through_bridges clip pauses during 48f bridge at 4.0s..6.0s)
  const bridgeGapState = model.parseState(JSON.stringify({
    boxes: [
      {id: 'b1', frames: 96, exact: true},
      {id: 'b2', frames: 96, exact: true, cut: true},
    ],
    bridges: [
      {before: 'b2', mode: 'insert', frames: 48, kept: true},
    ],
    audio_clips: [
      {
        slot: 'audio1',
        title: 'Paused Across Bridge',
        file: {type: 'input', filename: 'paused.wav'},
        start: 2.0,
        source_start: 0,
        duration: 6.0,
        source_duration: 10.0,
        in_full_video: true,
        gain_db: 0,
      },
    ],
  }));
  const expEditor = {
    state: bridgeGapState,
    playheadFrame: 96,
    readOnly: [],
    selected: 0,
    status: {ok: true, boxes: []},
    host: {
      connected: () => ({images: [], audios: [], videos: [], video_audios: []}),
      viewUrl,
      context: () => 39,
      undoStep: () => {},
      settings: () => ({width: 960, height: 540}),
    },
    commit() { exp.render(); },
    promptDraftsReady: () => true,
  };
  const exp = new ExpandedTimeline(expEditor, {onClose: () => {}});
  exp.active = true;
  exp.render();
  // Scrub halfway into the 48-frame inserted bridge (output 5.0s, inside gap [4.0s, 6.0s])
  exp._bridgeScrub = {before: 'b2', frac: 0.5};
  exp.placePlayhead(96);
  const expKfBtnGap = all(exp.audioRail).find((n) => n.classList?.contains('h3ct-audio-kf-add') && n.dataset?.audioSlot === 'audio1');
  assert.equal(expKfBtnGap?.disabled, true, 'Expanded lane header +◆ disabled inside inserted bridge gap');
  assert.equal(exp.addAudioKeyframeAtPlayhead('audio1'), false, 'cannot insert keyframe inside inserted bridge gap');
  assert.equal(bridgeGapState.audio_clips[0].volume_keyframes, undefined);

  // Move out of bridge gap into post-bridge segment (base frame 120 -> output 7.0s)
  exp._bridgeScrub = null;
  exp.placePlayhead(120);
  assert.equal(expKfBtnGap?.disabled, false, 'Expanded lane header +◆ re-enables once playhead enters post-bridge segment');
  assert.equal(exp.addAudioKeyframeAtPlayhead('audio1'), true);
  assert.ok(Math.abs(bridgeGapState.audio_clips[0].volume_keyframes[0].t_sec - 3.0) < 1e-3);
  exp.destroy();

  // (c) box_windows silence gap between two boxes (b1: 0..2s, silence 2..6s, b2: 6..8s)
  const {editor, lanes} = makeEditor([
    {
      slot: 'audio4',
      title: 'Box Gap Audio',
      file: {type: 'input', filename: 'gap.wav'},
      start: 0,
      source_start: 0,
      duration: 8,
      source_duration: 10,
      in_full_video: true,
      gain_db: -2,
      box_windows: {
        by_box: {
          b1: {offset: 0, source_start: 0, duration: 2},
          b2: {offset: 2, source_start: 2, duration: 2},
        },
      },
    },
  ]);
  lanes.selected = 'audio4';
  editor.playheadFrame = 72; // 3.0s: inside silence gap between b1 [0..2s] and b2 [6..8s]
  lanes.renderLanes(800);
  lanes.renderSettings();
  const addBtnGap = all(lanes.settings).find((n) => n.classList?.contains('h3ct-audio-kf-add-btn'));
  const laneBtnGap = all(lanes.lanes).find((n) => n.classList?.contains('h3ct-audio-kf-add') && n.dataset?.audioSlot === 'audio4');
  assert.equal(addBtnGap.disabled, true, 'Audio Settings + Add keyframe disabled inside box_windows silence gap');
  assert.equal(laneBtnGap.disabled, true, 'Compact lane header +◆ disabled inside box_windows silence gap');
  assert.equal(lanes.addKeyframeAtPlayhead('audio4'), false, 'addKeyframeAtPlayhead rejects box_windows silence gap');
  assert.equal(editor.state.audio_clips[0].volume_keyframes, undefined);

  // Move playhead into b2 segment (frame 168 = 7.0s -> 1.0s into b2 -> local 2 + 1 = 3.0s)
  editor.playheadFrame = 168;
  lanes.syncPlayheadState();
  assert.equal(addBtnGap.disabled, false, 'syncPlayheadState re-enables Audio Settings + Add keyframe in b2 segment');
  assert.equal(laneBtnGap.disabled, false, 'syncPlayheadState re-enables Compact lane header +◆ in b2 segment');
  assert.equal(lanes.addKeyframeAtPlayhead('audio4'), true);
  assert.ok(Math.abs(editor.state.audio_clips[0].volume_keyframes[0].t_sec - 3.0) < 1e-3);
});

test('PR #787 review: baseFrameToOutputFrame handles non-exact off-grid, retimed, trimmed, and disabled-adjacent boxes consistently with computeExpandedSpans', () => {
  // (a) Non-exact off-grid box (frames: 50 -> playedFrames snaps up to 56 on 17k+5 fresh grid) before inserted bridge
  const offGridState = model.parseState(JSON.stringify({
    boxes: [
      {id: 'b1', frames: 50}, // non-exact -> visibleFrames = 56
      {id: 'b2', frames: 96, exact: true, cut: true},
    ],
    bridges: [
      {before: 'b2', mode: 'insert', frames: 48, kept: true},
    ],
  }));
  const offGridSpans = computeExpandedSpans(offGridState);
  const b1Vis = model.visibleFrames(offGridState, 0);
  assert.equal(b1Vis, 56, 'off-grid non-exact box frames=50 snaps to 56 on 17k+5 fresh grid');
  assert.equal(offGridSpans.bridgeSpans.b2.baseFrame, b1Vis, 'computeExpandedSpans places bridge at visibleFrames(b1)');
  assert.equal(model.baseFrameToOutputFrame(offGridState, 50), 50, 'raw box.frames=50 is still before snapped bridge boundary 56');
  assert.equal(model.baseFrameToOutputFrame(offGridState, b1Vis - 1), b1Vis - 1, 'before snapped bridge boundary is unshifted');
  assert.equal(model.baseFrameToOutputFrame(offGridState, b1Vis), b1Vis + 48, 'at snapped bridge boundary shifts by bridge frames');

  // (b) Trimmed & retimed box before inserted bridge (96f trimmed to [12, 84] = 72f at 2x speed -> 36 visible frames)
  const retimedState = model.parseState(JSON.stringify({
    boxes: [
      {id: 'b1', frames: 96, exact: true, trim_in: 12, trim_out: 84, speed: 2.0},
      {id: 'b2', frames: 96, exact: true, cut: true},
    ],
    bridges: [
      {before: 'b2', mode: 'insert', frames: 24, kept: true},
    ],
  }));
  const retimedVis = model.visibleFrames(retimedState, 0);
  assert.equal(retimedVis, 36);
  const retimedSpans = computeExpandedSpans(retimedState);
  assert.equal(retimedSpans.bridgeSpans.b2.baseFrame, 36);
  assert.equal(model.baseFrameToOutputFrame(retimedState, 35), 35, 'before retimed/trimmed bridge boundary is unshifted');
  assert.equal(model.baseFrameToOutputFrame(retimedState, 36), 60, 'at retimed/trimmed bridge boundary shifts by 24 frames');

  // (c) Disabled-adjacent bridge is ignored (no shift when either preceding or target box is disabled)
  const disabledPrevState = model.parseState(JSON.stringify({
    boxes: [
      {id: 'b1', frames: 96, exact: true, disabled: true},
      {id: 'b2', frames: 96, exact: true, cut: true},
    ],
    bridges: [
      {before: 'b2', mode: 'insert', frames: 48, kept: true},
    ],
  }));
  assert.equal(model.baseFrameToOutputFrame(disabledPrevState, 120), 120, 'bridge after disabled box adds 0 frames');

  const disabledTargetState = model.parseState(JSON.stringify({
    boxes: [
      {id: 'b1', frames: 96, exact: true},
      {id: 'b2', frames: 96, exact: true, cut: true, disabled: true},
    ],
    bridges: [
      {before: 'b2', mode: 'insert', frames: 48, kept: true},
    ],
  }));
  assert.equal(model.baseFrameToOutputFrame(disabledTargetState, 120), 120, 'bridge before disabled box adds 0 frames');
});

test('PR #787 review: tracks-mode unlocked clip spanning an inserted bridge maps post-bridge keyframes without +bridgeDur shift and matches ExpandedTimeline', () => {
  const makeTracksBridgeState = () => model.parseState(JSON.stringify({
    tracks: [
      {id: 'v1', kind: 'video', name: 'V1'},
      {id: 'a1', kind: 'audio', name: 'A1'},
    ],
    boxes: [
      {id: 'b1', track: 'v1', start: 0, frames: 96, exact: true},
      {id: 'b2', track: 'v1', start: 96, frames: 96, exact: true, cut: true},
    ],
    bridges: [
      {before: 'b2', mode: 'insert', frames: 48, kept: true},
    ],
    audio_clips: [
      {
        slot: 'audio1',
        track: 'a1',
        title: 'Spanning Tracks Clip',
        file: {type: 'input', filename: 'tracks-span.wav'},
        start: 1.0, // base 1s..7s (spans bridge at 4s)
        source_start: 0,
        duration: 6.0,
        source_duration: 10.0,
        in_full_video: true,
        gain_db: -1,
      },
    ],
  }));

  const compactState = makeTracksBridgeState();
  const compactEditor = {
    state: compactState,
    playheadFrame: 120, // base 5.0s -> 4.0s local into clip (1.0s..7.0s)
    readOnly: [],
    selected: 0,
    host: {
      connected: () => ({images: [], audios: [], videos: [], video_audios: []}),
      viewUrl,
      context: () => 39,
      undoStep: () => {},
    },
    commit() { compactLanes.renderLanes(800); compactLanes.renderSettings(); },
    inspect() {},
    inspectClip() {},
  };
  const compactLanes = new AudioLanes(compactEditor);
  compactLanes.span = model.totalFrames(compactState);
  compactLanes.renderLanes(800);
  compactLanes.renderSettings();

  const expState = makeTracksBridgeState();
  const expEditor = {
    state: expState,
    playheadFrame: 120,
    readOnly: [],
    selected: 0,
    status: {ok: true, boxes: []},
    host: {
      connected: () => ({images: [], audios: [], videos: [], video_audios: []}),
      viewUrl,
      context: () => 39,
      undoStep: () => {},
      settings: () => ({width: 960, height: 540}),
    },
    commit() { exp.render(); },
    promptDraftsReady: () => true,
  };
  const exp = new ExpandedTimeline(expEditor, {onClose: () => {}});
  exp.active = true;
  exp.render();
  exp.placePlayhead(120);

  // Post-bridge at base 5.0s (frame 120) -> local t_sec = 4.0s (NOT shifted to 6.0s!)
  assert.equal(compactLanes.addKeyframeAtPlayhead('audio1'), true);
  assert.equal(exp.addAudioKeyframeAtPlayhead('audio1'), true);
  assert.ok(Math.abs(compactState.audio_clips[0].volume_keyframes[0].t_sec - 4.0) < 1e-3,
    `Compact tracks-mode post-bridge keyframe should be 4.0s, got ${compactState.audio_clips[0].volume_keyframes[0].t_sec}`);
  assert.equal(compactState.audio_clips[0].volume_keyframes[0].t_sec, expState.audio_clips[0].volume_keyframes[0].t_sec);

  // Last bridgeDur seconds of clip (base 6.5s = frame 156 -> local 5.5s) is accepted, not rejected!
  compactEditor.playheadFrame = 156;
  exp.placePlayhead(156);
  assert.equal(compactLanes.addKeyframeAtPlayhead('audio1'), true, 'last bridgeDur seconds accepted in Compact Timeline');
  assert.equal(exp.addAudioKeyframeAtPlayhead('audio1'), true, 'last bridgeDur seconds accepted in Expanded Timeline');
  assert.ok(Math.abs(compactState.audio_clips[0].volume_keyframes[1].t_sec - 5.5) < 1e-3);
  assert.equal(compactState.audio_clips[0].volume_keyframes[1].t_sec, expState.audio_clips[0].volume_keyframes[1].t_sec);

  // Scrubbing inside the bridge gap in Expanded Timeline is rejected
  exp._bridgeScrub = {before: 'b2', frac: 0.5};
  exp.placePlayhead(96);
  assert.equal(exp.addAudioKeyframeAtPlayhead('audio1'), false, 'bridge gap rejected in tracks mode');
  exp.destroy();
});

test('PR #787 review: syncPlayheadState updates settingsKey in place so subsequent renderSettings skips DOM rebuild', () => {
  const {editor, lanes} = makeEditor([
    {
      slot: 'audio4',
      title: 'SyncKey',
      file: {type: 'input', filename: 'sync.wav'},
      start: 2.0,
      source_start: 0,
      duration: 3.0,
      source_duration: 10.0,
      in_full_video: true,
    },
  ]);
  lanes.selected = 'audio4';
  editor.playheadFrame = 0; // outside clip
  lanes.renderSettings();
  const initialBtn = all(lanes.settings).find((n) => n.classList?.contains('h3ct-audio-kf-add-btn'));
  assert.equal(initialBtn.disabled, true);

  // Move inside clip and sync in place
  editor.playheadFrame = 72; // 3.0s inside [2..5s]
  lanes.syncPlayheadState();
  assert.equal(initialBtn.disabled, false);

  // Next renderSettings() must skip rebuilding DOM (same button element instance)
  lanes.renderSettings();
  const afterBtn = all(lanes.settings).find((n) => n.classList?.contains('h3ct-audio-kf-add-btn'));
  assert.strictEqual(afterBtn, initialBtn, 'renderSettings() reused existing DOM because syncPlayheadState updated settingsKey');
});

