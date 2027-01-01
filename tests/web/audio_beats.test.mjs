import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom} from './fake_dom.mjs';
import {AudioLanes} from '../../web/h3c_audio_lanes.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import {resolveWindows} from '../../web/h3c_audio_windows.mjs';
import {collectSnapPoints} from '../../web/h3c_timeline_interactions.mjs';

installDom();
const createElement = document.createElement;
document.createElement = tag => {
  const element = createElement(tag);
  if (tag === 'audio') element.pause = () => {};
  return element;
};

function audioLanes() {
  const clips = ['audio1', 'audio2'].map((slot, index) => ({slot, title: slot, file: {filename: `${slot}.wav`},
    start: index * 4, source_start: 0, duration: 4, source_duration: 4}));
  const editor = {state: {boxes: [], audio_clips: clips}, host: {connected: () => ({audios: []}),
    viewUrl: file => `/beats/${file.filename}`}};
  const lanes = new AudioLanes(editor);
  lanes.settings.querySelector = selector => lanes.settings.children.find(child => child.tagName === selector.toUpperCase());
  lanes.renderSettings();
  return lanes;
}

test('beat controls belong to the selected audio inspector and analyse only its file', async () => {
  const lanes = audioLanes(), requested = [];
  assert.equal(lanes.header.contains(lanes.beatButton), false);
  assert.equal(lanes.settings.contains(lanes.beatButton), true);
  lanes.selected = 'audio2';
  lanes.renderSettings();
  assert.match(lanes.beatButton.textContent, /@audio2/);
  const originalFetch = globalThis.fetch, originalContext = globalThis.OfflineAudioContext;
  globalThis.fetch = async url => { requested.push(url); return {ok: true, arrayBuffer: async () => new ArrayBuffer(0)}; };
  globalThis.OfflineAudioContext = class {
    async decodeAudioData() {
      const samples = new Float32Array(44100);
      for (let i = 0; i < samples.length; i += 5512) samples.fill(1, i, i + 60);
      return {numberOfChannels: 1, length: samples.length, sampleRate: 11025, getChannelData: () => samples};
    }
  };
  try {
    await lanes.detectBeats();
    assert.deepEqual(requested, ['/beats/audio2.wav']);
    assert.equal(lanes.beats.has('/beats/audio1.wav'), false);
    assert.ok(lanes.beats.get('/beats/audio2.wav').length > 0);
    assert.match(lanes.beatMessage.textContent, /@audio2.*beats/);
    lanes.selected = 'audio1';
    lanes.renderSettings();
    assert.doesNotMatch(lanes.beatMessage.textContent, /@audio2/);
  } finally {
    globalThis.fetch = originalFetch;
    globalThis.OfflineAudioContext = originalContext;
  }
});

test('beatFrames hoists audioBoxSpans and resolveWindows outside the per-beat loop and skips spans when no beats exist', () => {
  let bridgesReads = 0;
  let clip1ThroughReads = 0;
  let clip2ThroughReads = 0;
  const boxes = [
    {id: 'b1', frames: 73, trim_in: 4, cut: true, prompt: 'A.', seed: 1},
    {id: 'b2', frames: 73, freeze: {frames: 48}, cut: true, prompt: 'B.', seed: 2},
    {id: 'b3', frames: 73, cut: true, prompt: 'C.', seed: 3},
  ];
  const bridgesData = [{before: 'b2', frames: 17, status: 'done', keep: true}];
  const clip1 = {
    slot: 'audio1',
    title: 'audio1',
    file: {filename: 'a1.wav'},
    start: 0,
    source_start: 0.5,
    duration: 10,
    source_duration: 10,
    get through_bridges() { clip1ThroughReads += 1; return true; },
  };
  const clip2 = {
    slot: 'audio2',
    title: 'audio2',
    file: {filename: 'a2.wav'},
    start: 0,
    source_start: 0,
    duration: 10,
    source_duration: 10,
    box_windows: {
      by_box: {
        b1: {offset: 0, source_start: 0, duration: 2.5},
        b3: {offset: 0.25, source_start: 4, duration: 2.0},
      },
      placement: {start: 0, source_start: 0, duration: 10},
    },
    get through_bridges() { clip2ThroughReads += 1; return false; },
  };
  const clip3Disabled = {
    slot: 'audio3',
    title: 'audio3',
    file: {filename: 'a3.wav'},
    start: 0,
    source_start: 0,
    duration: 10,
    source_duration: 10,
  };
  const state = {
    version: 1,
    boxes,
    get bridges() { bridgesReads += 1; return bridgesData; },
    audio_clips: [clip1, clip2, clip3Disabled],
    disabled_refs: ['audio3'],
  };
  const editor = {
    state,
    host: {connected: () => ({audios: []}), viewUrl: (f) => `/beats/${f.filename}`},
  };
  const lanes = new AudioLanes(editor);
  lanes.snapInput.checked = true;

  // No detected beats (and disabled clip with beats): audioBoxSpans and resolveWindows must not run.
  lanes.beats.set('/beats/a3.wav', [0.5, 1.0, 1.5]);
  lanes.beats.set('/beats/a1.wav', []);
  assert.equal(lanes.snapping, false);
  assert.equal(bridgesReads, 0, 'snapping/beatFrames must skip audioBoxSpans when no enabled clip has beats');
  assert.equal(clip1ThroughReads, 0, 'empty beats array must skip resolveWindows');
  assert.equal(clip2ThroughReads, 0, 'missing beats must skip resolveWindows');

  // Populate 60 beats on both enabled clips, including boundary values.
  const beats1 = Array.from({length: 60}, (_, i) => i * 0.25);
  const beats2 = [0, 1.25, 2.5, 4.0, 5.5, 6.0, 7.5];
  lanes.beats.set('/beats/a1.wav', beats1);
  lanes.beats.set('/beats/a2.wav', beats2);

  const actual = lanes.beatFrames();
  // audioBoxSpans reads state.bridges once (and keptBridges reads it once when non-empty) = at most 2 reads per audioBoxSpans call,
  // never scaling with the 67 total beats!
  assert.ok(bridgesReads <= 2, `expected audioBoxSpans to run once per beatFrames() call, saw ${bridgesReads} bridges reads`);
  // Both clip1 (through_bridges) and clip2 (box_windows) enter boxWindows, reading through_bridges twice (L46 + L63) once per clip.
  assert.equal(clip1ThroughReads, 2, 'resolveWindows must run once for clip1 outside the per-beat loop');
  assert.equal(clip2ThroughReads, 2, 'resolveWindows must run once for clip2 outside the per-beat loop');

  // Verify exact frame-list parity against the unhoisted per-beat formula.
  const expected = [];
  for (const clip of [clip1, clip2]) {
    const clipBeats = lanes.beats.get(lanes.sourceUrl(clip));
    for (const beat of clipBeats) {
      for (const window of resolveWindows(clip, model.audioBoxSpans(state))) {
        if (beat >= window.source_start && beat < window.source_start + window.duration) {
          expected.push((window.start + beat - window.source_start) * model.FPS);
        }
      }
    }
  }
  assert.deepEqual(actual, expected, 'hoisted beatFrames() must match exact unhoisted frame values and ordering');
});

test('snapBeatFrames and collectSnapPoints invoke beatFrames at most once when checked and zero times when unchecked', () => {
  const lanes = audioLanes();
  let calls = 0;
  lanes.beatFrames = () => {
    calls += 1;
    return [24, 48, 72];
  };
  const state = {
    version: 1,
    boxes: [{id: 'c1', frames: 90, cut: true, prompt: '', seed: 1}],
    markers: [],
  };

  // Unchecked: 0 calls
  lanes.snapInput.checked = false;
  assert.deepEqual(lanes.snapBeatFrames(), []);
  assert.equal(lanes.snapping, false);
  const ptsOff = collectSnapPoints(state, {id: 'c1', audioLanes: lanes});
  assert.equal(ptsOff.some((p) => p.kind === 'beat'), false);
  assert.equal(calls, 0, 'beatFrames must not be called when snapInput is unchecked');

  // Checked: snapBeatFrames calls beatFrames once, collectSnapPoints calls beatFrames once
  lanes.snapInput.checked = true;
  assert.deepEqual(lanes.snapBeatFrames(), [24, 48, 72]);
  assert.equal(calls, 1, 'snapBeatFrames must invoke beatFrames once');

  const ptsOn = collectSnapPoints(state, {id: 'c1', audioLanes: lanes});
  assert.equal(calls, 2, 'collectSnapPoints must invoke beatFrames once (not twice via snapping + beatFrames)');
  assert.deepEqual(ptsOn.filter((p) => p.kind === 'beat').map((p) => p.frame), [24, 48, 72]);

  // Plain mock { snapping, beatFrames } fallback still works
  let mockCalls = 0;
  const mockLanes = {snapping: true, beatFrames: () => { mockCalls += 1; return [36]; }};
  const ptsMock = collectSnapPoints(state, {id: 'c1', audioLanes: mockLanes});
  assert.equal(mockCalls, 1);
  assert.deepEqual(ptsMock.filter((p) => p.kind === 'beat').map((p) => p.frame), [36]);
});
