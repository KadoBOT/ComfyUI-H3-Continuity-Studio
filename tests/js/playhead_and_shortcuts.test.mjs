import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { installDom, findAll } from '../web/fake_dom.mjs';

const root = fileURLToPath(new URL('../..', import.meta.url));
const readWeb = (name) => readFileSync(path.join(root, 'web', name), 'utf8');

function setupDom() {
  installDom();
  const proto = Object.getPrototypeOf(document.createElement('div'));
  proto.getBoundingClientRect = function () {
    return this._rect ?? { left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100 };
  };
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
  proto.querySelectorAll = () => [];
  proto.querySelector = () => null;
  proto.setCustomValidity = () => {};
  proto.pause = () => {};
  proto.load = () => {};
  proto.play = () => Promise.resolve();
  proto.closest = function (selector) {
    const classes = String(selector || '')
      .split(',')
      .map((part) => part.trim())
      .filter((part) => part.startsWith('.'))
      .map((part) => part.slice(1));
    if (!classes.length) return null;
    let cur = this;
    while (cur) {
      if (classes.some((name) => cur.classList?.contains?.(name))) return cur;
      cur = cur.parentNode;
    }
    return null;
  };
  Object.defineProperty(proto, 'isConnected', {
    configurable: true,
    get() { return Boolean(this.parentNode); },
  });
  globalThis.CustomEvent ??= class CustomEvent {
    constructor(type, init = {}) {
      this.type = type;
      this.bubbles = Boolean(init.bubbles);
      this.detail = init.detail;
    }
  };
  globalThis.getComputedStyle = (node) => ({
    touchAction: '',
    getPropertyValue: (prop) => String(node?.style?.[prop] ?? ''),
  });
}

// --- Structural assertions (from Task 1 brief) ---

test('013ebb5 gaps: feedbackEl uses hasTextGenerator, Play join supports .h3cx-studio, playhead is not trapped in hidden trackEl', () => {
  const editorSrc = readWeb('h3c_timeline_editor.mjs');
  const trackSrc = readWeb('h3c_track_editor.mjs');
  assert.doesNotMatch(editorSrc, /feedbackEl\.hidden\s*=\s*!this\.host\.story\?\.\(\)/);
  assert.match(editorSrc, /hasTextGenerator/);
  assert.match(editorSrc, /closest\?\.\(['"]\.h3cx-studio,\s*\.h3cs['"]\)/);
  assert.doesNotMatch(editorSrc, /replaceChanged\(this\.trackEl,\s*\[\.\.\.nodes,\s*this\.playheads\[1\]\]/);
  assert.match(editorSrc, /h3ct-playhead-overlay[^}]*overflow:\s*hidden/);
  assert.match(trackSrc, /\.h3ct-lane\.h3ct-independent>\.h3ct-stack/);
  const timelineSrc = readWeb('h3c_timeline.js');
  assert.match(timelineSrc, /hasTextGenerator\(\)[\s\S]*?if\s*\(input\?\.link\s*==\s*null\)\s*return\s+false;/);
});

test('013ebb5 gaps: AudioLanes measures track-head-adjusted lane width in independent tracks mode', () => {
  const audioSrc = readWeb('h3c_audio_lanes.mjs');
  assert.match(audioSrc, /laneTrackWidth|h3ct-track-head/);
});

// --- Behavioral unit tests for exported pure math helpers ---

test('pure playhead helpers compute clamped ratios, CSS calc expressions, and exact pixel X in legacy and independent modes', async () => {
  const editorMod = await import('../../web/h3c_timeline_editor.mjs');
  assert.equal(typeof editorMod.playheadFraction, 'function', 'playheadFraction should be exported');
  assert.equal(typeof editorMod.playheadLeftCss, 'function', 'playheadLeftCss should be exported');
  assert.equal(typeof editorMod.playheadPixelX, 'function', 'playheadPixelX should be exported');

  // Ratio clamping & null handling
  assert.equal(editorMod.playheadFraction(null, 100), null);
  assert.equal(editorMod.playheadFraction(Number.NaN, 100), null);
  assert.equal(editorMod.playheadFraction(-10, 100), 0);
  assert.equal(editorMod.playheadFraction(0, 100), 0);
  assert.equal(editorMod.playheadFraction(25, 100), 0.25);
  assert.equal(editorMod.playheadFraction(150, 100), 1);

  // CSS calc expression uses --h3ct-playhead-offset
  assert.equal(editorMod.playheadLeftCss(null, 100), null);
  assert.equal(
    editorMod.playheadLeftCss(50, 100),
    'calc(var(--h3ct-playhead-offset, 0px) + 0.500000 * (100% - var(--h3ct-playhead-offset, 0px)))',
  );
  assert.equal(
    editorMod.playheadLeftCss(0, 100),
    'calc(var(--h3ct-playhead-offset, 0px) + 0.000000 * (100% - var(--h3ct-playhead-offset, 0px)))',
  );

  // Legacy mode (0px offset)
  assert.equal(editorMod.playheadPixelX(0, 100, 1000, 0), 0);
  assert.equal(editorMod.playheadPixelX(50, 100, 1000, 0), 500);
  assert.equal(editorMod.playheadPixelX(100, 100, 1000, 0), 1000);

  // Independent tracks mode desktop (68px track head)
  assert.equal(editorMod.playheadPixelX(0, 100, 1000, 68), 68);
  assert.equal(editorMod.playheadPixelX(50, 100, 1000, 68), 534);
  assert.equal(editorMod.playheadPixelX(100, 100, 1000, 68), 1000);
  // Zoomed 2x desktop independent tracks (2000px zoomed width, 68px track head -> 68 + 0.5 * 1932 = 1034)
  assert.equal(editorMod.playheadPixelX(50, 100, 2000, 68), 1034);

  // Independent tracks mode touch / coarse pointer (96px track head)
  assert.equal(editorMod.playheadPixelX(0, 100, 1000, 96), 96);
  assert.equal(editorMod.playheadPixelX(50, 100, 1000, 96), 548);
  assert.equal(editorMod.playheadPixelX(100, 100, 1000, 96), 1000);
});

test('pure AudioLanes width helpers compute track-head-adjusted lane widths in legacy and independent modes', async () => {
  const audioMod = await import('../../web/h3c_audio_lanes.mjs');
  assert.equal(typeof audioMod.parseTrackHeadOffset, 'function', 'parseTrackHeadOffset should be exported');
  assert.equal(typeof audioMod.computeLaneTrackWidth, 'function', 'computeLaneTrackWidth should be exported');

  assert.equal(audioMod.parseTrackHeadOffset('68px'), 68);
  assert.equal(audioMod.parseTrackHeadOffset(' 96px '), 96);
  assert.equal(audioMod.parseTrackHeadOffset(0), 0);
  assert.equal(audioMod.parseTrackHeadOffset('', 68), 68);
  assert.equal(audioMod.parseTrackHeadOffset('auto', 96), 96);

  // Legacy mode keeps full width without subtracting track head
  assert.equal(
    audioMod.computeLaneTrackWidth({ lanesWidth: 1000, laneWidth: 0, independent: false, trackHeadOffset: 68 }),
    1000,
  );
  assert.equal(
    audioMod.computeLaneTrackWidth({ lanesWidth: 1000, laneWidth: 1000, independent: false, trackHeadOffset: 96 }),
    1000,
  );

  // Independent desktop (68px): subtracts offset when laneWidth is unmeasured or equals lanesWidth
  assert.equal(
    audioMod.computeLaneTrackWidth({ lanesWidth: 1000, laneWidth: 0, independent: true, trackHeadOffset: '68px' }),
    932,
  );
  assert.equal(
    audioMod.computeLaneTrackWidth({ lanesWidth: 1000, laneWidth: 1000, independent: true, trackHeadOffset: '68px' }),
    932,
  );
  // Prefers real CSS-inset lane measurement when smaller than lanesWidth
  assert.equal(
    audioMod.computeLaneTrackWidth({ lanesWidth: 1000, laneWidth: 932, independent: true, trackHeadOffset: '68px' }),
    932,
  );

  // Independent touch (96px) and zoomed width
  assert.equal(
    audioMod.computeLaneTrackWidth({ lanesWidth: 1000, laneWidth: 0, independent: true, trackHeadOffset: '96px' }),
    904,
  );
  assert.equal(
    audioMod.computeLaneTrackWidth({ lanesWidth: 2000, laneWidth: 1904, independent: true, trackHeadOffset: '96px' }),
    1904,
  );

  // Clamps at 0 when container narrower than track head
  assert.equal(
    audioMod.computeLaneTrackWidth({ lanesWidth: 40, laneWidth: 0, independent: true, trackHeadOffset: 68 }),
    0,
  );
});

// --- Behavioral DOM tests for TimelineEditor & AudioLanes ---

test('TimelineEditor feedbackEl gates on hasTextGenerator or story, Play join shows in .h3cx-studio, and unified playhead aligns across modes', async () => {
  setupDom();
  const { TimelineEditor } = await import('../../web/h3c_timeline_editor.mjs');
  const tracks = await import('../../web/h3c_tracks.mjs');

  let hasGen = false;
  let storyNode = null;
  const makeHost = (doc) => ({
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(value) { this.text = value; },
    context: () => 22,
    connected: () => ({ images: [], audios: [] }),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    changed() {},
    hasTextGenerator: () => hasGen,
    story: () => storyNode,
  });

  // 1) feedbackEl gating (standalone hasTextGenerator without H3C_Story)
  const legacyDoc = {
    version: 1,
    boxes: [
      { id: 'a', frames: 90, cut: true, prompt: 'First clip.' },
      { id: 'b', frames: 68, cut: false, prompt: 'Second clip.' },
    ],
  };
  const editor = new TimelineEditor(makeHost(legacyDoc));
  assert.equal(editor.feedbackEl.hidden, true, 'hidden when neither hasTextGenerator nor story is connected');

  hasGen = true;
  editor.renderHead();
  assert.equal(editor.feedbackEl.hidden, false, 'visible with standalone text_generator and zero H3C_Story node');

  hasGen = false;
  storyNode = {};
  editor.renderHead();
  assert.equal(editor.feedbackEl.hidden, false, 'still visible with legacy H3C_Story node');

  editor.state.boxes.forEach((box) => { box.prompt = '   '; });
  editor.renderHead();
  assert.equal(editor.feedbackEl.hidden, true, 'hidden when no clip has a non-empty prompt');
  editor.state.boxes[0].prompt = 'First clip.';
  editor.state.boxes[1].prompt = 'Second clip.';

  // 2) Play join visible in .h3cx-studio (and hidden outside Studio)
  editor.setStatus({
    ok: true,
    message: 'done',
    full_video: { file: { filename: 'seq_full.mp4' } },
    full_video_clock: [[0, 158, 0, 1]],
    boxes: [{ id: 'a', status: 'done' }, { id: 'b', status: 'done' }],
  });
  editor.select(1);
  assert.equal(editor.playJoinButton.hidden, true, 'hidden outside .h3cx-studio / .h3cs');

  const studioShell = document.createElement('div');
  studioShell.className = 'h3cx-studio';
  studioShell.append(editor.root);
  const playedRegions = [];
  studioShell.addEventListener('h3c-play-region', (event) => playedRegions.push(event.detail));
  editor.renderPanelInfo();
  assert.equal(editor.playJoinButton.hidden, false, 'visible inside .h3cx-studio');
  editor.playJoinButton.click();
  assert.deepEqual(playedRegions, [{ start: 2, end: 5.5 }]);

  // 3) Unified playhead overlay in legacy mode (not trapped in trackEl / rulerEl / audioLanes.lanes)
  assert.ok(editor.playheadOverlay, 'editor exposes unified playheadOverlay');
  assert.equal(editor.playheadOverlay.parentNode, editor.laneEl);
  assert.equal(findAll(editor.trackEl, (n) => n.classList?.contains?.('h3ct-playhead')).length, 0);
  assert.equal(findAll(editor.rulerEl, (n) => n.classList?.contains?.('h3ct-playhead')).length, 0);
  assert.equal(findAll(editor.audioLanes.lanes, (n) => n.classList?.contains?.('h3ct-playhead')).length, 0);

  editor.span = 100;
  editor.setPlayhead(50);
  assert.equal(editor.playheadOverlay.hidden, false);
  assert.equal(editor.playheadEl.hidden, false);
  assert.equal(editor.laneEl.style['--h3ct-playhead-offset'], '0px');
  assert.equal(
    editor.playheadEl.style.left,
    'calc(var(--h3ct-playhead-offset, 0px) + 0.500000 * (100% - var(--h3ct-playhead-offset, 0px)))',
  );

  editor.setPlayhead(null);
  assert.equal(editor.playheadOverlay.hidden, true);
  assert.equal(editor.playheadEl.hidden, true);

  // 4) Unified playhead overlay in .h3ct-independent tracks mode
  const tracksDoc = {
    version: 1,
    requires: [tracks.FEATURE],
    tracks: [
      { id: 'v1', type: 'video', name: 'Video 1' },
      { id: 'a1', type: 'audio', name: 'Audio 1' },
    ],
    boxes: [{ id: 'a', track: 'v1', start: 0, frames: 96, cut: true, prompt: 'Tracked clip.' }],
    audio_clips: [
      { slot: 'audio1', track: 'a1', title: 'Track audio', start: 0, source_start: 0, duration: 4, source_duration: 10 },
    ],
  };
  const trackEditorInstance = new TimelineEditor(makeHost(tracksDoc));
  assert.equal(trackEditorInstance.laneEl.classList.contains('h3ct-independent'), true);
  trackEditorInstance.span = 200;
  trackEditorInstance.setPlayhead(50);
  assert.equal(trackEditorInstance.playheadOverlay.parentNode, trackEditorInstance.laneEl);
  assert.equal(trackEditorInstance.playheadOverlay.hidden, false);
  assert.match(String(trackEditorInstance.laneEl.style['--h3ct-playhead-offset']), /var\(--h3ct-track-head/);
  assert.equal(
    trackEditorInstance.playheadEl.style.left,
    'calc(var(--h3ct-playhead-offset, 0px) + 0.250000 * (100% - var(--h3ct-playhead-offset, 0px)))',
  );

  // 5) AudioLanes.laneTrackWidth() & drag alignment in legacy vs independent tracks mode
  trackEditorInstance.audioLanes.lanes._rect = { left: 0, top: 0, width: 1000, height: 40 };
  const audioLaneEl = findAll(
    trackEditorInstance.audioLanes.lanes,
    (n) => n.classList?.contains?.('h3ct-audio-lane') && !n.classList?.contains?.('h3ct-row'),
  )[0];
  assert.ok(audioLaneEl, 'tracks mode renders an .h3ct-audio-lane');
  // Path A: fallback to computed --h3ct-track-head when lane rect matches container (no CSS layout engine)
  audioLaneEl._rect = { left: 0, top: 0, width: 1000, height: 40 };
  assert.equal(trackEditorInstance.audioLanes.laneTrackWidth(), 932, 'subtracts default 68px desktop track head');
  // Touch 96px via --h3ct-track-head computed style
  trackEditorInstance.laneEl.style['--h3ct-track-head'] = '96px';
  assert.equal(trackEditorInstance.audioLanes.laneTrackWidth(), 904, 'subtracts 96px touch track head');
  // Path B: prefers actual browser-measured inset .h3ct-audio-lane width when smaller than lanes container
  audioLaneEl._rect = { left: 68, top: 0, width: 932, height: 40 };
  assert.equal(trackEditorInstance.audioLanes.laneTrackWidth(), 932, 'uses measured inset .h3ct-audio-lane width');
  audioLaneEl._rect = { left: 96, top: 0, width: 904, height: 40 };
  assert.equal(trackEditorInstance.audioLanes.laneTrackWidth(), 904);
  // Dragging 452px on a 904px active audio track with span=240f (10s) shifts start by exactly 5.0s
  trackEditorInstance.audioLanes.span = 240;
  const audioClip = trackEditorInstance.state.audio_clips[0];
  trackEditorInstance.audioLanes.drag(
    { button: 0, pointerType: 'mouse', pointerId: 7, clientX: 100, preventDefault() {}, stopPropagation() {} },
    audioClip,
    'move',
  );
  trackEditorInstance.audioLanes.root.dispatchEvent({ type: 'pointermove', pointerId: 7, clientX: 552 });
  trackEditorInstance.audioLanes.root.dispatchEvent({ type: 'pointerup', pointerId: 7, clientX: 552 });
  assert.equal(audioClip.start, 5);

  // 6) Playhead overlay vertical bounds span Ruler + TrackEditor + Stack + AudioLanes (skipping Stills above)
  Object.assign(trackEditorInstance.rulerEl, { offsetParent: trackEditorInstance.laneEl, offsetTop: 74, offsetHeight: 16 });
  Object.assign(trackEditorInstance.trackEl, { offsetParent: trackEditorInstance.laneEl, offsetTop: 90, offsetHeight: 0 });
  Object.assign(trackEditorInstance.trackEditor.root, { offsetParent: trackEditorInstance.laneEl, offsetTop: 90, offsetHeight: 144 });
  Object.assign(trackEditorInstance.audioLanes.lanes, { offsetParent: trackEditorInstance.laneEl, offsetTop: 234, offsetHeight: 40 });
  trackEditorInstance.placePlayhead(200);
  assert.equal(trackEditorInstance.playheadOverlay.style.top, '74px');
  assert.equal(trackEditorInstance.playheadOverlay.style.height, '200px');

  // Legacy mode does NOT subtract track head
  editor.audioLanes.lanes._rect = { left: 0, top: 0, width: 1000, height: 40 };
  assert.equal(editor.audioLanes.laneTrackWidth(), 1000);

  // Guard: AudioLanes.laneTrackWidth() handles null/undefined editor.state safely
  const { AudioLanes } = await import('../../web/h3c_audio_lanes.mjs');
  const bareLanes = new AudioLanes({ state: null, host: { connected: () => ({ audios: [] }) } });
  bareLanes.lanes._rect = { left: 0, top: 0, width: 640, height: 40 };
  assert.equal(bareLanes.laneTrackWidth(), 640);

  editor.destroy();
  trackEditorInstance.destroy();
});

test('steady-state 60Hz setPlayhead ticks skip layout reads and unchanged CSS var writes, and renderTrack calls placePlayhead once', async () => {
  setupDom();
  const { TimelineEditor } = await import('../../web/h3c_timeline_editor.mjs');
  const tracks = await import('../../web/h3c_tracks.mjs');

  const doc = {
    version: 1,
    requires: [tracks.FEATURE],
    tracks: [{ id: 'v1', type: 'video', name: 'Video 1' }],
    boxes: [{ id: 'a', track: 'v1', start: 0, frames: 96, cut: true, prompt: 'Tracked clip.' }],
  };
  const editor = new TimelineEditor({
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(value) { this.text = value; },
    context: () => 22,
    connected: () => ({ images: [], audios: [] }),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    changed() {},
  });

  // Instrument setProperty on laneEl.style and layout getters on rulerEl
  let offsetWrites = 0;
  editor.laneEl.style.setProperty = function (k, v) {
    if (k === '--h3ct-playhead-offset') offsetWrites += 1;
    this[k] = v;
  };
  let layoutReads = 0;
  let rulerHeight = 16;
  Object.defineProperty(editor.rulerEl, 'offsetParent', { configurable: true, get() { layoutReads += 1; return editor.laneEl; } });
  Object.defineProperty(editor.rulerEl, 'offsetTop', { configurable: true, get() { layoutReads += 1; return 74; } });
  Object.defineProperty(editor.rulerEl, 'offsetHeight', { configurable: true, get() { layoutReads += 1; return rulerHeight; } });
  Object.assign(editor.trackEditor.root, { offsetParent: editor.laneEl, offsetTop: 90, offsetHeight: 48 });

  editor.span = 200;
  // Transition hidden -> visible syncs bounds once
  editor.setPlayhead(50);
  assert.ok(layoutReads > 0, 'hidden -> visible transition measures vertical bounds');
  assert.equal(editor.playheadOverlay.style.top, '74px');
  assert.equal(editor.playheadOverlay.style.height, '64px');

  // Steady-state 60Hz ticks must perform ZERO layout reads and ZERO redundant --h3ct-playhead-offset writes
  layoutReads = 0;
  offsetWrites = 0;
  editor.setPlayhead(51);
  editor.setPlayhead(52);
  editor.setPlayhead(100);
  assert.equal(layoutReads, 0, 'steady-state 60Hz setPlayhead ticks must not read offsetTop/offsetHeight/offsetParent');
  assert.equal(offsetWrites, 0, 'steady-state 60Hz setPlayhead ticks must not re-write unchanged --h3ct-playhead-offset');
  assert.equal(
    editor.playheadEl.style.left,
    'calc(var(--h3ct-playhead-offset, 0px) + 0.500000 * (100% - var(--h3ct-playhead-offset, 0px)))',
  );

  // renderTrack() must call placePlayhead at most once (not twice via TrackEditor.render())
  let placeCalls = 0;
  const origPlace = editor.placePlayhead.bind(editor);
  editor.placePlayhead = (...args) => { placeCalls += 1; return origPlace(...args); };
  editor.renderTrack();
  assert.equal(placeCalls, 1, 'renderTrack() must invoke placePlayhead exactly once');

  // Expanding video lanes via TrackEditor's toggle button re-syncs playhead bounds
  placeCalls = 0;
  Object.assign(editor.trackEditor.root, { offsetParent: editor.laneEl, offsetTop: 90, offsetHeight: 144 });
  const expandBtn = findAll(editor.trackEditor.rows, (n) => n.tagName === 'BUTTON' && n.getAttribute('aria-expanded') === 'false')[0];
  assert.ok(expandBtn, 'TrackEditor renders an expand toggle button');
  expandBtn.click();
  assert.equal(placeCalls, 1, 'TrackEditor expand/collapse toggle re-syncs playhead bounds');
  assert.equal(editor.playheadOverlay.style.height, '160px');

  editor.destroy();
});

// --- Task 7: Multi-Take Batching (1..6) 4-Trap Fixes & Unblocked Insertion Bridges ---

test('Task 7: allocateBatchSeeds yields 1..6 unique seeds, preserves fixed seed on run 0 without mutating it, and clamps MAX_TAKES = 6', async () => {
  const takesMod = await import('../../web/h3c_takes.mjs');
  const editorMod = await import('../../web/h3c_timeline_editor.mjs');
  assert.equal(takesMod.MAX_TAKES, 6, 'MAX_TAKES must be clamped to 6');
  assert.equal(typeof editorMod.allocateBatchSeeds, 'function', 'allocateBatchSeeds must be exported');
  assert.equal(typeof editorMod.buildRunRequest, 'function', 'buildRunRequest must be exported');

  // Fixed seed mode: preserves savedSeed on run 0, unique random seeds on runs 1..count-1
  const fixedSeeds = editorMod.allocateBatchSeeds(6, 424242, 'fixed');
  assert.equal(fixedSeeds.length, 6);
  assert.equal(fixedSeeds[0], 424242);
  assert.equal(new Set(fixedSeeds).size, 6, 'all 6 seeds must be unique');

  // Clamping: > 6 clamps to 6, < 1 clamps to 1
  assert.equal(editorMod.allocateBatchSeeds(12, 424242, 'fixed').length, 6);
  assert.equal(editorMod.allocateBatchSeeds(0, 424242, 'fixed').length, 1);

  // Randomize mode: never repeats savedSeed and all seeds unique
  const randomSeeds = editorMod.allocateBatchSeeds(5, 424242, 'randomize');
  assert.equal(randomSeeds.length, 5);
  assert.equal(new Set(randomSeeds).size, 5);
  assert.equal(randomSeeds.includes(424242), false);

  // buildRunRequest covers box, layer, patch, bridge, receipt, seedOverride, deferFullVideo
  assert.deepEqual(
    editorMod.buildRunRequest({ box: 2, receipt: { box: 'b' }, seedOverride: 99, deferFullVideo: true }),
    { render_box: 2, rebuild_continuity: { box: 'b' }, render_seed: 99, defer_full_video: true },
  );
  assert.deepEqual(
    editorMod.buildRunRequest({ layer: 'b2v1', seedOverride: 101, deferFullVideo: true }),
    { render_layer: 'b2v1', render_seed: 101, defer_full_video: true },
  );
  assert.deepEqual(
    editorMod.buildRunRequest({ patch: 'p1', seedOverride: 202, deferFullVideo: false }),
    { render_patch: 'p1', render_seed: 202 },
  );
});

test('Task 7: queueBatchTarget passes receipt ONLY on run 0, sets deferFullVideo = (run < count - 1), preserves fixed seed, and works for box, layer, and patch', async () => {
  setupDom();
  const { TimelineEditor } = await import('../../web/h3c_timeline_editor.mjs');
  const receipt = { box: 'a', fingerprint: 'b'.repeat(64) };
  const doc = {
    version: 1,
    requires: ['video-layers-1'],
    boxes: [
      {
        id: 'a',
        frames: 90,
        cut: true,
        seed: 777,
        seed_mode: 'fixed',
        prompt: 'Main clip.',
        layers: [{ id: 'av2', seed: 888, prompt: 'Layer 2.', first: '', last: '', previews: [], memory: 'off', memories: [], dialogue: 'cues' }],
        switch: { cuts: [{ at: 30, to: 'av2' }], fade: 6, sound: 'screen' },
      },
    ],
  };

  const calls = [];
  let preflightCalls = [];
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(value) { this.text = value; },
    context: () => 22,
    connected: () => ({ images: [], audios: [] }),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    changed() {},
    preflight: async (box, count, rebuild) => {
      preflightCalls.push({ box, count, rebuild });
      return { cancelled: false, receipt };
    },
    queue: async (count, box, bridge, rcpt, layer, patch, options) => {
      calls.push({ count, box, bridge, receipt: rcpt, layer, patch, options });
    },
  };
  const editor = new TimelineEditor(host);
  // Attach a patch on state box 0 for patch batching test (even before Task 8 model adds parseState patches)
  editor.state.boxes[0].patches = [{ id: 'p1', kind: 'ai_chunk', in_frame: 10, out_frame: 40, seed: 999, prompt: 'Edit.' }];

  // Compact Takes: [1..6] selector must be mounted beside boxRenderButton
  assert.ok(editor.countInput.parentNode, 'countInput must be mounted in the panel DOM');
  assert.equal(editor.countInput.options.length, 6, 'Takes selector must offer 1..6');

  // 1) Box batch (count = 4, rebuild = true, fixed seed 777)
  const boxOutcome = await editor.queueBatchTarget({ count: 4, boxIndex: 0, rebuild: true });
  assert.equal(boxOutcome.queued, 4);
  assert.equal(editor.state.boxes[0].seed, 777, 'fixed saved seed must NOT be mutated');
  assert.equal(calls.length, 4);
  assert.equal(calls[0].box, 1);
  assert.equal(calls[0].receipt, receipt, 'receipt must be passed on run === 0');
  assert.equal(calls[1].receipt, null, 'receipt must NOT be passed on run === 1');
  assert.equal(calls[2].receipt, null, 'receipt must NOT be passed on run === 2');
  assert.equal(calls[3].receipt, null, 'receipt must NOT be passed on run === 3');
  assert.deepEqual(calls.map((c) => c.options.deferFullVideo), [true, true, true, false]);
  const boxSeeds = calls.map((c) => c.options.seedOverride);
  assert.equal(boxSeeds[0], 777);
  assert.equal(new Set(boxSeeds).size, 4);
  assert.equal(preflightCalls.length, 1);

  // 2) Layer batch (count = 3)
  calls.length = 0;
  preflightCalls = [];
  const layerOutcome = await editor.queueBatchTarget({ count: 3, boxIndex: 0, layerId: 'av2', rebuild: true });
  assert.equal(layerOutcome.queued, 3);
  assert.equal(editor.state.boxes[0].layers[0].seed, 888, 'layer fixed seed must NOT be mutated');
  assert.equal(preflightCalls.length, 1);
  assert.equal(preflightCalls[0].rebuild, false, 'layer batch never requests a box continuation rebuild');
  assert.equal(calls.length, 3);
  assert.deepEqual(calls.map((c) => c.layer), ['av2', 'av2', 'av2']);
  assert.deepEqual(calls.map((c) => c.box), [null, null, null]);
  assert.deepEqual(calls.map((c) => c.receipt), [null, null, null]);
  assert.deepEqual(calls.map((c) => c.options.deferFullVideo), [true, true, false]);
  const layerSeeds = calls.map((c) => c.options.seedOverride);
  assert.equal(layerSeeds[0], 888);
  assert.equal(new Set(layerSeeds).size, 3);

  // 3) Patch batch (count = 3)
  calls.length = 0;
  const patchOutcome = await editor.queueBatchTarget({ count: 3, boxIndex: 0, patchId: 'p1' });
  assert.equal(patchOutcome.queued, 3);
  assert.equal(editor.state.boxes[0].patches[0].seed, 999, 'patch fixed seed must NOT be mutated');
  assert.equal(calls.length, 3);
  assert.deepEqual(calls.map((c) => c.patch), ['p1', 'p1', 'p1']);
  assert.deepEqual(calls.map((c) => c.box), [null, null, null]);
  assert.deepEqual(calls.map((c) => c.layer), [null, null, null]);
  assert.deepEqual(calls.map((c) => c.receipt), [null, null, null]);
  assert.deepEqual(calls.map((c) => c.options.deferFullVideo), [true, true, false]);
  const patchSeeds = calls.map((c) => c.options.seedOverride);
  assert.equal(patchSeeds[0], 999);
  assert.equal(new Set(patchSeeds).size, 3);

  // 4) boxRenderButton click uses countInput value (e.g. 3) and resets countInput back to '1'; randomize mode commits once
  calls.length = 0;
  let commitCount = 0;
  const origCommit = editor.commit.bind(editor);
  editor.commit = (...args) => { commitCount += 1; return origCommit(...args); };
  editor.state.boxes[0].seed = 777;
  editor.state.boxes[0].seed_mode = 'randomize';
  editor.countInput.value = '3';
  editor.boxRenderButton.click();
  await new Promise((resolve) => setTimeout(resolve, 10));
  assert.equal(calls.length, 3, 'clicking boxRenderButton with Takes=3 must queue 3 runs');
  assert.equal(commitCount, 1, 'randomize batch commits ONCE before loop');
  assert.notEqual(editor.state.boxes[0].seed, 777);
  assert.equal(editor.countInput.value, '1', 'Takes resets to 1 after all takes queue');
  assert.equal(new Set(calls.map((c) => c.options.seedOverride)).size, 3);
  assert.equal(calls.map((c) => c.options.seedOverride).includes(777), false);

  // 5) Structural verification on web/h3c_timeline.js unified queue/postRun & draftBridge wiring
  const timelineJs = readWeb('h3c_timeline.js');
  assert.match(timelineJs, /queue:\s*\(count,\s*box,\s*bridge,\s*receipt,\s*layer,\s*patch,\s*options\)/);
  assert.match(timelineJs, /async\s+postRun\([^)]*seedOverride[^)]*deferFullVideo/);
  assert.match(timelineJs, /draftBridge/);

  editor.destroy();
});

test('Task 7: BridgePanel wires AI Draft Bridge to StoryClient.draftBridge and shows trimmed/patched and edge-stale badges', async () => {
  setupDom();
  const model = await import('../../web/h3c_timeline_model.mjs');
  const { BridgePanel, bridgeBadges } = await import('../../web/h3c_bridges.mjs');
  const { StoryClient } = await import('../../web/h3c_story_client.mjs');

  const draftRequests = [];
  const storyClient = new StoryClient({
    fetchImpl: async (url, init) => {
      draftRequests.push({ url, body: JSON.parse(init.body) });
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({
          ok: true,
          prompt: 'Camera glides smoothly through warm rain into the doorway.',
          note: 'Drafted from closing and opening keyframes.',
        }),
      };
    },
  });

  const value = model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Noir street.',
    boxes: [
      { id: 'a', frames: 100, exact: true, prompt: 'One.', seed: 1, cut: true },
      { id: 'b', frames: 90, prompt: 'Two.', seed: 2, cut: true },
    ],
    bridges: [{ before: 'b', frames: 29, seed: 7, prompt: 'Old prompt.' }],
  }));
  // Simulate trimmed & edge-stale status + outdated (`kept`) box
  value.boxes[0].trim_out = 50;
  assert.equal(model.bridgeProblem(value, 1), '', 'droppedFrames and trim_out >= 5 must NOT block insertion bridge');
  value.boxes[0].trim_out = 4;
  assert.match(model.bridgeProblem(value, 1), /at least 5/, 'visibleFrames < 5 must block insertion bridge');
  value.boxes[0].trim_out = 50;

  let commits = 0;
  let queued = 0;
  const mockEditor = {
    state: value,
    selected: 1,
    stale: false,
    queuing: false,
    readOnly: [],
    status: {
      ok: true,
      boxes: [{ id: 'a', status: 'outdated' }, { id: 'b', status: 'done' }],
      bridges: [{ box: 'b', mode: 'insert', status: 'pending', note: "box 1's closing edge changed", edited_edges: true, edge_stale: true }],
    },
    host: { projectAttached: false, context: () => 39, storyClient },
    box() { return this.state.boxes[this.selected]; },
    statusOf(b) { return this.status.boxes.find((item) => item.id === b?.id); },
    bridgeStatusOf(id) { return this.status.bridges.find((item) => item.box === id); },
    commit() { commits += 1; },
    queueBridge() { queued += 1; },
  };

  const panel = new BridgePanel(mockEditor);
  assert.equal(panel.blocked('insert'), '', 'outdated (kept) box must NOT block Insert bridge');
  panel.render();

  // Badges for trimmed/patched footage AND edge-stale
  const badges = bridgeBadges(value, 1, mockEditor.status.bridges[0]);
  assert.ok(badges.some((b) => b.kind === 'edited'), 'must include edited footage badge');
  assert.ok(badges.some((b) => b.kind === 'stale'), 'must include edge-stale badge');
  assert.equal(panel.badgesEl.hidden, false);
  assert.equal(panel.badgesEl.children.length, 2);

  // AI Draft Bridge button calls StoryClient.draftBridge and fills prompt without queueing GPU
  assert.ok(panel.draftButton, 'BridgePanel must expose draftButton');
  assert.equal(panel.draftButton.textContent, 'AI Draft Bridge');
  assert.equal(panel.draftButton.disabled, false);
  await panel.draftWithAI();
  assert.equal(draftRequests.length, 1);
  assert.equal(draftRequests[0].url, '/h3c/story/bridge-draft');
  assert.equal(draftRequests[0].body.before_box_id, 'a');
  assert.equal(draftRequests[0].body.after_box_id, 'b');
  assert.equal(value.bridges[0].prompt, 'Camera glides smoothly through warm rain into the doorway.');
  assert.equal(panel.promptEl.value, 'Camera glides smoothly through warm rain into the doorway.');
  assert.equal(commits, 1);
  assert.equal(queued, 0, 'AI Draft Bridge must NEVER auto-queue GPU');

  // Non-trimming trim_out === rendered frames must NOT trigger the edited-footage badge (Minor #6)
  const untrimmedState = model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Scene',
    boxes: [
      { id: 'b1', frames: 56, trim_out: 56, prompt: 'One.', seed: 1, cut: true, first: '', last: '' },
      { id: 'b2', frames: 56, prompt: 'Two.', seed: 2, cut: true, first: '', last: '' },
    ],
    bridges: [{ before: 'b2', frames: 29, seed: 3, prompt: 'Cut.' }],
  }));
  assert.deepEqual(bridgeBadges(untrimmedState, 1, { status: 'done', edited_edges: false, edge_stale: false }), []);

  // Switching clip selection or bridge mode hides/clears stale draftNoteEl (Minor #5)
  assert.equal(panel.draftNoteEl.hidden, false);
  mockEditor.selected = 0;
  panel.render();
  assert.equal(panel.draftNoteEl.hidden, true);
  assert.equal(panel.draftNoteEl.textContent, '');
  mockEditor.selected = 1;
  panel.render();
  assert.equal(panel.draftNoteEl.hidden, true);
  await panel.draftWithAI();
  assert.equal(panel.draftNoteEl.hidden, false);
  model.setBridgeMode(value, 1, 'replace');
  panel.render();
  assert.equal(panel.draftNoteEl.hidden, true);
  assert.equal(panel.draftNoteEl.textContent, '');
});
