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
