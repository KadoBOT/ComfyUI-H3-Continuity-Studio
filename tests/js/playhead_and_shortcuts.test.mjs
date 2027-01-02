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

test('renderTrack performs zero synchronous layout reads across 100 drag frames and coalesces deferred playhead bounds sync', async () => {
  setupDom();
  const { TimelineEditor } = await import('../../web/h3c_timeline_editor.mjs');
  const tracks = await import('../../web/h3c_tracks.mjs');

  const origRaf = globalThis.requestAnimationFrame;
  const origCancelRaf = globalThis.cancelAnimationFrame;
  let nextRafId = 1;
  const pendingRafs = new Map();
  const cancelledIds = [];
  globalThis.requestAnimationFrame = (cb) => {
    const id = nextRafId++;
    pendingRafs.set(id, cb);
    return id;
  };
  globalThis.cancelAnimationFrame = (id) => {
    cancelledIds.push(id);
    pendingRafs.delete(id);
  };

  try {
    const doc = {
      version: 1,
      requires: [tracks.FEATURE],
      tracks: [{ id: 'v1', type: 'video', name: 'Video 1' }],
      boxes: [{
        id: 'a',
        track: 'v1',
        start: 0,
        frames: 96,
        cut: true,
        prompt: 'Tracked clip.',
        patches: [{ id: 'p1', start: 0, frames: 24, prompt: 'Patch.' }],
      }],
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

    let trackEditorHeight = 48;
    const targets = [
      ['rulerEl', editor.rulerEl, () => 74, () => 16],
      ['trackEl', editor.trackEl, () => 90, () => 48],
      ['trackEditor.root', editor.trackEditor.root, () => 90, () => trackEditorHeight],
      ['stackEl', editor.stackEl, () => 138, () => 24],
      ['audioLanes.lanes', editor.audioLanes.lanes, () => 162, () => 40],
    ];
    let layoutGetterReads = 0;
    const elementsRead = new Set();
    for (const [name, node, getTop, getHeight] of targets) {
      Object.defineProperty(node, 'offsetParent', {
        configurable: true,
        get() { layoutGetterReads += 1; elementsRead.add(name); return editor.laneEl; },
      });
      Object.defineProperty(node, 'offsetTop', {
        configurable: true,
        get() { layoutGetterReads += 1; elementsRead.add(name); return getTop(); },
      });
      Object.defineProperty(node, 'offsetHeight', {
        configurable: true,
        get() { layoutGetterReads += 1; elementsRead.add(name); return getHeight(); },
      });
    }

    editor.span = 200;
    // Hidden -> visible transition still syncs bounds synchronously
    editor.setPlayhead(50);
    assert.ok(layoutGetterReads > 0, 'hidden -> visible transition measures bounds synchronously');
    assert.equal(editor.playheadOverlay.style.top, '74px');
    assert.equal(editor.playheadOverlay.style.height, '128px');

    // Simulate 100 interactive drag redraws: 0 synchronous layout reads and 1 coalesced rAF
    layoutGetterReads = 0;
    elementsRead.clear();
    pendingRafs.clear();
    for (let i = 0; i < 100; i++) {
      editor.span = 200 + i;
      editor.renderTrack();
    }
    assert.equal(layoutGetterReads, 0, '100 renderTrack() drag frames must perform zero synchronous layout reads');
    assert.equal(elementsRead.size, 0, 'no elements may be layout-read synchronously during renderTrack()');
    assert.equal(pendingRafs.size, 1, '100 renderTrack() calls must coalesce into a single rAF bounds sync');
    const expectedLeft = `calc(var(--h3ct-playhead-offset, 0px) + ${(50 / 299).toFixed(6)} * (100% - var(--h3ct-playhead-offset, 0px)))`;
    assert.equal(editor.playheadEl.style.left, expectedLeft, 'horizontal playhead position updates synchronously');

    // Flushing the single coalesced rAF syncs updated vertical bounds
    trackEditorHeight = 160;
    const [[rafId, rafCb]] = [...pendingRafs.entries()];
    pendingRafs.delete(rafId);
    rafCb();
    assert.ok(layoutGetterReads > 0, 'deferred rAF callback measures overlay bounds');
    assert.equal(editor.playheadOverlay.style.height, '176px');

    // Hidden playhead does not schedule rAF on renderTrack()
    editor.setPlayhead(null);
    pendingRafs.clear();
    layoutGetterReads = 0;
    editor.renderTrack();
    assert.equal(pendingRafs.size, 0, 'hidden playhead must not schedule deferred bounds sync');
    assert.equal(layoutGetterReads, 0, 'hidden playhead renderTrack() performs zero layout reads');

    // destroy() cancels pending rAF and guards against stale callback execution
    editor.setPlayhead(50);
    pendingRafs.clear();
    cancelledIds.length = 0;
    editor.renderTrack();
    assert.equal(pendingRafs.size, 1);
    const [[staleId, staleCb]] = [...pendingRafs.entries()];
    editor.destroy();
    assert.deepEqual(cancelledIds, [staleId], 'destroy() must cancel pending playhead bounds sync rAF');
    layoutGetterReads = 0;
    staleCb();
    assert.equal(layoutGetterReads, 0, 'stale rAF callback after destroy() must not touch layout');

    // Headless environment without requestAnimationFrame does not throw
    delete globalThis.requestAnimationFrame;
    delete globalThis.cancelAnimationFrame;
    const headlessEditor = new TimelineEditor({
      text: JSON.stringify(doc),
      read() { return this.text; },
      write(value) { this.text = value; },
      context: () => 22,
      connected: () => ({ images: [], audios: [] }),
      viewUrl: (file) => `/view?filename=${file.filename}`,
      changed() {},
    });
    headlessEditor.span = 200;
    headlessEditor.setPlayhead(25);
    assert.doesNotThrow(() => headlessEditor.renderTrack());
    headlessEditor.destroy();
  } finally {
    if (origRaf === undefined) delete globalThis.requestAnimationFrame;
    else globalThis.requestAnimationFrame = origRaf;
    if (origCancelRaf === undefined) delete globalThis.cancelAnimationFrame;
    else globalThis.cancelAnimationFrame = origCancelRaf;
  }
});

test('renderTrack skips unchanged h3ct-independent writes and updates class before width reads on mode transitions', async () => {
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

  const events = [];
  const measuredAudioWidths = [];
  const origStillsWidth = editor.stillsWidth.bind(editor);
  const origAudioWidth = editor.audioLanes.width.bind(editor.audioLanes);
  const origTrackEditorRender = editor.trackEditor.render.bind(editor.trackEditor);
  const protoClassList = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(editor.laneEl), 'classList');

  editor.stillsWidth = () => { events.push('stillsWidth'); return origStillsWidth(); };
  editor.audioLanes.width = () => {
    const w = origAudioWidth();
    events.push('audioLanes.width');
    measuredAudioWidths.push(w);
    return w;
  };
  editor.trackEditor.render = (...args) => { events.push('trackEditor.render'); return origTrackEditorRender(...args); };
  Object.defineProperty(editor.laneEl, 'classList', {
    configurable: true,
    get() {
      const list = protoClassList.get.call(this);
      const origToggle = list.toggle.bind(list);
      list.toggle = (cls, force) => {
        if (cls === 'h3ct-independent') events.push(`toggle:${Boolean(force)}`);
        return origToggle(cls, force);
      };
      return list;
    },
  });

  // Steady state (independent=true): zero pre-draw classList.toggle writes in renderTrack
  assert.equal(editor.laneEl.classList.contains('h3ct-independent'), true);
  events.length = 0;
  measuredAudioWidths.length = 0;
  editor.renderTrack();
  const steadyBeforeTrackEditor = events.slice(0, events.indexOf('trackEditor.render'));
  assert.deepEqual(
    steadyBeforeTrackEditor,
    ['stillsWidth', 'audioLanes.width'],
    'unchanged h3ct-independent must not call classList.toggle in renderTrack',
  );
  // Default fake_dom getBoundingClientRect().width is 900; independent subtracts DEFAULT_TRACK_HEAD (68)
  assert.equal(measuredAudioWidths[0], 832);

  // Transition false -> true: classList.toggle must run before measuring widths
  editor.laneEl.classList.remove('h3ct-independent');
  events.length = 0;
  measuredAudioWidths.length = 0;
  editor.renderTrack();
  const falseToTrueBeforeTrackEditor = events.slice(0, events.indexOf('trackEditor.render'));
  assert.deepEqual(
    falseToTrueBeforeTrackEditor,
    ['toggle:true', 'stillsWidth', 'audioLanes.width'],
    'false -> true transition must update h3ct-independent before measuring widths',
  );
  assert.equal(editor.laneEl.classList.contains('h3ct-independent'), true);
  assert.equal(measuredAudioWidths[0], 832);

  // Regression: transition true -> false (independent -> compact) must remove h3ct-independent
  // BEFORE audioLanes.width() runs so it returns full non-independent width (900, not 900 - 68 = 832)
  editor.state = {
    version: 1,
    boxes: [{ id: 'a', frames: 96, cut: true, prompt: 'Compact clip.' }],
  };
  assert.equal(tracks.enabled(editor.state), false);
  assert.equal(editor.laneEl.classList.contains('h3ct-independent'), true);
  events.length = 0;
  measuredAudioWidths.length = 0;
  editor.renderTrack();
  assert.deepEqual(
    events.slice(0, 3),
    ['toggle:false', 'stillsWidth', 'audioLanes.width'],
    'true -> false transition must remove h3ct-independent before measuring widths',
  );
  assert.equal(editor.laneEl.classList.contains('h3ct-independent'), false);
  assert.equal(
    measuredAudioWidths[0],
    900,
    'true -> false transition must return full non-independent audioLanes.width() without subtracting track head',
  );

  // Steady state (independent=false): zero pre-draw classList.toggle writes
  events.length = 0;
  measuredAudioWidths.length = 0;
  editor.renderTrack();
  assert.deepEqual(
    events.slice(0, 2),
    ['stillsWidth', 'audioLanes.width'],
    'unchanged compact state must not call classList.toggle in renderTrack',
  );
  assert.equal(measuredAudioWidths[0], 900);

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

// --- Task 9: Stage NLE Transport Bar, Guarded Shortcuts, Non-Destructive Gestures, Markers & Multi-Select ---

function setupStudioDom() {
  setupDom();
  const proto = Object.getPrototypeOf(document.createElement('div'));
  proto.focus ??= function () { document.activeElement = this; };
  proto.blur ??= function () { if (document.activeElement === this) document.activeElement = document.body; };
  proto.getClientRects ??= () => [{ left: 0, top: 0, width: 100, height: 20 }];
  proto.setPointerCapture ??= () => {};
  const origDispatch = proto.dispatchEvent;
  if (!proto._h3cTargetWrapped) {
    proto._h3cTargetWrapped = true;
    proto.dispatchEvent = function (event) {
      if (event && event.target === undefined) event.target = this;
      return origDispatch.call(this, event);
    };
  }
  if (!('nextSibling' in proto)) {
    Object.defineProperty(proto, 'nextSibling', {
      configurable: true,
      get() {
        if (!this.parentNode) return null;
        const list = this.parentNode.childNodes;
        const idx = list.indexOf(this);
        return idx >= 0 ? (list[idx + 1] ?? null) : null;
      },
    });
  }
  proto.insertBefore ??= function (node, ref) {
    node.parentNode?.removeChild(node);
    const idx = ref ? this.childNodes.indexOf(ref) : -1;
    if (idx < 0) this.childNodes.push(node);
    else this.childNodes.splice(idx, 0, node);
    node.parentNode = this;
    return node;
  };
  globalThis.MutationObserver ??= class MutationObserver {
    observe() {}
    disconnect() {}
  };
  proto.matches = function (selector) {
    if (!selector) return false;
    return String(selector).split(',').some((raw) => {
      const s = raw.trim();
      if (s === 'video:not(.h3cx-live)') return this.tagName === 'VIDEO' && !this.classList.contains('h3cx-live');
      if (s === '[contenteditable]:not([contenteditable="false"])') {
        const ce = this.getAttribute?.('contenteditable');
        return Boolean(this.isContentEditable) || (ce != null && String(ce).toLowerCase() !== 'false');
      }
      if (s.startsWith('.')) return this.classList?.contains?.(s.slice(1));
      return this.tagName?.toLowerCase() === s.toLowerCase();
    });
  };
  proto.closest = function (selector) {
    let cur = this;
    while (cur && cur.nodeType === 1) {
      if (cur.matches?.(selector)) return cur;
      cur = cur.parentNode;
    }
    return null;
  };
  proto.querySelectorAll = function (selector) {
    return findAll(this, (node) => node !== this && node.nodeType === 1 && node.matches?.(selector));
  };
  proto.querySelector = function (selector) {
    return this.querySelectorAll(selector)[0] ?? null;
  };
  proto.style_setProperty ??= true;
  const origCreate = document.createElement;
  document.createElement = (tag) => {
    const node = origCreate(tag);
    node.style.setProperty ??= function (k, v) { this[k] = v; };
    node.style.removeProperty ??= function (k) { delete this[k]; };
    if (String(tag).toLowerCase() === 'video') {
      node.currentTime = 0;
      node.duration = 20;
      node.playbackRate = 1;
      node.paused = true;
      node.readyState = 4;
      node.pause = () => { node.paused = true; };
      node.play = () => { node.paused = false; return Promise.resolve(); };
    }
    return node;
  };
  document.body ??= document.createElement('body');
  document.documentElement ??= document.createElement('html');
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  globalThis.window ??= {};
  globalThis.innerWidth = 1400;
  globalThis.innerHeight = 900;
  globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.requestAnimationFrame = () => 1;
  globalThis.cancelAnimationFrame = () => {};
}

function makeKeyEvent(key, target, opts = {}) {
  let prevented = false;
  let stopped = false;
  return {
    type: opts.type ?? 'keydown',
    bubbles: opts.bubbles ?? true,
    key,
    code: opts.code ?? (key === ' ' ? 'Space' : ''),
    shiftKey: Boolean(opts.shiftKey),
    ctrlKey: Boolean(opts.ctrlKey),
    metaKey: Boolean(opts.metaKey),
    altKey: Boolean(opts.altKey),
    repeat: Boolean(opts.repeat),
    isComposing: Boolean(opts.isComposing),
    keyCode: opts.keyCode ?? 0,
    target,
    get defaultPrevented() { return prevented; },
    get stopped() { return stopped; },
    preventDefault() { prevented = true; opts.preventDefault?.(); },
    stopPropagation() { stopped = true; opts.stopPropagation?.(); },
  };
}

function makeStudioHarness(doc, { status = null, tracksMode = false } = {}) {
  setupStudioDom();
  return Promise.all([
    import('../../web/h3c_studio.mjs'),
    import('../../web/h3c_timeline_editor.mjs'),
    import('../../web/h3c_transport.mjs'),
  ]).then(([{ Studio }, { TimelineEditor }, transportMod]) => {
    const queued = [];
    const host = {
      text: JSON.stringify(doc),
      read() { return this.text; },
      write(value) { this.text = value; },
      context: () => 39,
      connected: () => ({ images: [], audios: [] }),
      viewUrl: (file) => `/view?filename=${file.filename}`,
      changed() {},
      undoStep() {},
      history: { canUndo: false, canRedo: false, entries: [], index: 0, endGroup() {} },
      watch: () => ({ running: false, preview: null }),
      runningBox: () => null,
      title: () => 'Test Sequence',
      titleOf: (id) => id,
      savedBar: document.createElement('span'),
      preflight: async () => ({ cancelled: false, receipt: null }),
      queue: async (...args) => { queued.push(args); },
    };
    const editor = new TimelineEditor(host);
    host.editor = editor;
    if (status) editor.setStatus(status);
    const studio = new Studio();
    studio.host = host;
    studio.root.hidden = false;
    document.body.append(studio.root);
    studio.borrow();
    studio.refresh();
    return { studio, editor, host, queued, transportMod };
  });
}

test('NLE shortcuts ignore events when focus is inside text inputs/textareas/selects/contenteditable', async () => {
  const doc = {
    version: 1,
    boxes: [
      { id: 'a', frames: 124, cut: true, prompt: 'First.', seed: 1 },
      { id: 'b', frames: 68, cut: true, prompt: 'Second.', seed: 2 },
    ],
  };
  const { studio, editor } = await makeStudioHarness(doc, {
    status: {
      ok: true,
      message: 'done',
      full_video: { file: { filename: 'full.mp4' } },
      full_video_clock: [[0, 192, 0, 1]],
      boxes: [
        { id: 'a', status: 'done', video: { file: { filename: 'a.mp4', v: 'T1' }, frames: 124, fps: 24 } },
        { id: 'b', status: 'done', video: { file: { filename: 'b.mp4', v: 'T2' }, frames: 68, fps: 24 } },
      ],
    },
  });
  const video = document.createElement('video');
  video.dataset.view = 'full';
  video.currentTime = 2.0;
  video.paused = true;
  studio.screen.replaceChildren(video);
  editor.setPlayhead(48);

  const editableNodes = [
    Object.assign(document.createElement('input'), { type: 'text' }),
    document.createElement('textarea'),
    document.createElement('select'),
    (() => { const d = document.createElement('div'); d.setAttribute('contenteditable', 'true'); d.isContentEditable = true; return d; })(),
  ];

  for (const node of editableNodes) {
    document.activeElement = node;
    for (const [key, opts] of [
      [' ', {}],
      ['j', {}],
      ['k', {}],
      ['l', {}],
      ['ArrowLeft', {}],
      ['ArrowRight', {}],
      ['ArrowRight', { shiftKey: true }],
      ['i', {}],
      ['o', {}],
      ['x', { altKey: true }],
      ['s', {}],
      ['m', {}],
      ['Delete', {}],
      ['Backspace', {}],
      ['Delete', { shiftKey: true }],
    ]) {
      const ev = makeKeyEvent(key, node, opts);
      studio.key(ev);
      assert.equal(ev.defaultPrevented, false, `${node.tagName} must ignore NLE key '${key}'`);
    }
  }
  assert.equal(video.paused, true);
  assert.equal(video.currentTime, 2.0);
  assert.equal(editor.state.boxes.length, 2, 'Delete inside editable node must not delete clips');
  assert.equal(editor.state.markers, undefined, 'M inside editable node must not add marker');
  assert.equal(editor.activeRange(), null, 'I/O inside editable node must not set range');
  studio.giveBack();
  editor.destroy();
});

test('Step shortcuts step exact ±1/24s for arrows and ±17/24s for Shift+arrows, plus Space and J/K/L shuttle', async () => {
  const doc = {
    version: 1,
    boxes: [{ id: 'a', frames: 124, cut: true, prompt: 'Clip.', seed: 1 }],
  };
  const { studio, editor } = await makeStudioHarness(doc, {
    status: {
      ok: true,
      message: 'done',
      full_video: { file: { filename: 'full.mp4' } },
      full_video_clock: [[0, 124, 0, 1]],
      boxes: [{ id: 'a', status: 'done', video: { file: { filename: 'a.mp4', v: 'T1' }, frames: 124, fps: 24 } }],
    },
  });
  const video = document.createElement('video');
  video.dataset.view = 'full';
  video.duration = 124 / 24;
  video.currentTime = 2.0; // frame 48
  video.paused = false;
  studio.screen.replaceChildren(video);
  document.activeElement = studio.root;

  // ArrowRight: exact +1/24s and pauses playing video
  studio.key(makeKeyEvent('ArrowRight', studio.root));
  assert.equal(video.paused, true);
  assert.ok(Math.abs(video.currentTime - (2.0 + 1 / 24)) < 1e-9);

  // ArrowLeft: exact -1/24s
  studio.key(makeKeyEvent('ArrowLeft', studio.root));
  assert.ok(Math.abs(video.currentTime - 2.0) < 1e-9);

  // Shift+ArrowRight: exact +17/24s (H3 latent-grid stride)
  studio.key(makeKeyEvent('ArrowRight', studio.root, { shiftKey: true }));
  assert.ok(Math.abs(video.currentTime - (2.0 + 17 / 24)) < 1e-9);

  // Shift+ArrowLeft: exact -17/24s
  studio.key(makeKeyEvent('ArrowLeft', studio.root, { shiftKey: true }));
  assert.ok(Math.abs(video.currentTime - 2.0) < 1e-9);

  // Space toggles play/pause
  studio.key(makeKeyEvent(' ', studio.root));
  assert.equal(video.paused, false);
  studio.key(makeKeyEvent(' ', studio.root));
  assert.equal(video.paused, true);

  // L -> 1x forward, L again -> 2x forward, K -> pause & reset rate, J -> reverse shuttle
  studio.key(makeKeyEvent('l', studio.root));
  assert.equal(video.paused, false);
  assert.equal(video.playbackRate, 1);
  studio.key(makeKeyEvent('l', studio.root));
  assert.equal(video.playbackRate, 2);
  studio.key(makeKeyEvent('k', studio.root));
  assert.equal(video.paused, true);
  assert.equal(video.playbackRate, 1);
  assert.equal(studio.shuttleSpeed, 0);

  const beforeReverse = video.currentTime;
  studio.key(makeKeyEvent('j', studio.root));
  assert.equal(studio.shuttleSpeed, -1);
  assert.ok(video.currentTime < beforeReverse, 'J reverse shuttle must step backward');
  studio.key(makeKeyEvent('j', studio.root));
  assert.equal(studio.shuttleSpeed, -2);
  studio.key(makeKeyEvent('k', studio.root));
  assert.equal(studio.shuttleSpeed, 0);

  studio.giveBack();
  editor.destroy();
});

test('StageTransport mounts beneath Stage, formats tabular timecode, emits transport events, supports M2 registerAction, and extends playRegion loop/take', async () => {
  const doc = {
    version: 1,
    boxes: [{ id: 'a', frames: 124, cut: true, prompt: 'Clip.', seed: 1 }],
  };
  const { studio, editor, transportMod } = await makeStudioHarness(doc, {
    status: {
      ok: true,
      message: 'done',
      full_video: { file: { filename: 'full.mp4' } },
      full_video_clock: [[0, 124, 0, 1]],
      boxes: [{ id: 'a', status: 'done', video: { file: { filename: 'a.mp4', v: 'T1' }, frames: 124, fps: 24 } }],
    },
  });

  // Mounted inside Timeline footer (`studio.track`) right above the lane so controls stay visible across tabs
  assert.ok(studio.transport, 'Studio must instantiate StageTransport');
  assert.equal(studio.transport.root.parentNode, studio.track, 'StageTransport mounts inside Timeline footer');
  assert.ok(!studio.player.children.includes(studio.transport.root), 'StageTransport is not mounted inside Viewer player');

  // Timecode formatting: MM:SS.FF · fN
  assert.equal(transportMod.formatTimecode(60, 24), '00:02.12 · f60');
  assert.equal(transportMod.formatTimecode(0, 24), '00:00.00 · f0');

  // Extensibility for Milestone 2 (Audio Patch, Fix Still Frame)
  let customClicks = 0;
  const customBtn = studio.transport.registerAction({
    id: 'audio-patch',
    label: 'Audio Patch',
    title: 'Add audio patch',
    onClick: () => { customClicks += 1; },
  });
  assert.ok(customBtn.parentNode, 'registerAction must mount custom action in transport bar');
  customBtn.click();
  assert.equal(customClicks, 1);

  // Emitted events check
  const seen = [];
  for (const type of ['h3c-range-set', 'h3c-split', 'h3c-branch', 'h3c-freeze', 'h3c-edit-chunk', 'h3c-toggle-loop']) {
    studio.transport.root.addEventListener(type, (e) => seen.push([type, e.detail]));
  }
  editor.setPlayhead(48);
  studio.transport.update({ frame: 48, playing: false, range: null, loop: false });
  assert.match(studio.transport.timecodeEl.textContent, /00:02\.00 · f48/);
  studio.transport.inButton.click();
  studio.transport.outButton.click();
  studio.transport.loopButton.click();
  studio.transport.splitButton.click();
  studio.transport.branchButton.click();
  studio.transport.freezeButton.click();
  studio.transport.editChunkButton.click();
  const emittedTypes = new Set(seen.map(([t]) => t));
  for (const req of ['h3c-range-set', 'h3c-split', 'h3c-branch', 'h3c-freeze', 'h3c-edit-chunk', 'h3c-toggle-loop']) {
    assert.ok(emittedTypes.has(req), `StageTransport must emit ${req}`);
  }

  // Extended Studio.playRegion({ start, end, view: 'take', loop: true })
  const video = document.createElement('video');
  video.dataset.view = 'take';
  video.dataset.box = 'a';
  video.readyState = 4;
  studio.screen.replaceChildren(video);
  studio.setView = (v) => { studio.view = v; };
  studio.playRegion({ start: 1.0, end: 2.5, view: 'take', loop: true });
  assert.equal(studio.view, 'take');
  assert.equal(video.currentTime, 1.0);
  assert.equal(video.paused, false);
  // Reaching end while loop:true seeks back to start and keeps playing
  video.currentTime = 2.6;
  video.dispatchEvent({ type: 'timeupdate' });
  assert.equal(video.currentTime, 1.0);
  assert.equal(video.paused, false);

  // loop:false pauses and cleans up
  studio.playRegion({ start: 1.0, end: 2.5, view: 'full', loop: false });
  assert.equal(studio.view, 'full');
  video.currentTime = 2.6;
  video.dispatchEvent({ type: 'timeupdate' });
  assert.equal(video.paused, true);

  studio.giveBack();
  editor.destroy();
});

test('Cross-cut [In, Out] selection routes Edit Chunk action to Bridge inspector for seam (i, i+1), while single-clip renders 17f ticks and creates patch with zero GPU queue', async () => {
  const doc = {
    version: 1,
    boxes: [
      { id: 'a', frames: 124, cut: true, prompt: 'Clip A.', seed: 1 },
      { id: 'b', frames: 68, cut: true, prompt: 'Clip B.', seed: 2 },
    ],
  };
  const { studio, editor, queued } = await makeStudioHarness(doc, {
    status: {
      ok: true,
      message: 'done',
      boxes: [
        { id: 'a', status: 'done', video: { file: { filename: 'a.mp4', v: 'T1' }, frames: 124, fps: 24 } },
        { id: 'b', status: 'done', video: { file: { filename: 'b.mp4', v: 'T2' }, frames: 68, fps: 24 } },
      ],
    },
  });
  document.activeElement = studio.root;

  // 1) Single-clip [42, 82) via I / O renders bracket + snapped 17f ticks [39, 85)
  editor.setPlayhead(42);
  studio.key(makeKeyEvent('i', studio.root));
  editor.setPlayhead(82);
  studio.key(makeKeyEvent('o', studio.root));
  assert.deepEqual(editor.activeRange(), { inFrame: 42, outFrame: 82 });

  const brackets = findAll(editor.trackEl, (n) => n.classList?.contains?.('h3ct-range-bracket'));
  assert.equal(brackets.length, 1, 'active [In, Out] bracket renders on clip');
  const snappedTicks = findAll(editor.trackEl, (n) => n.classList?.contains?.('h3ct-snapped-tick'));
  assert.equal(snappedTicks.length, 2, 'subtle 17m-5 snapped ticks render for single-clip range');
  assert.equal(snappedTicks[0].dataset.frame, '39');
  assert.equal(snappedTicks[1].dataset.frame, '85');

  // Edit Chunk on single clip creates patch and inspects it, NEVER queueing GPU
  const inspected = [];
  studio.root.addEventListener('h3c-inspect', (e) => inspected.push(e.detail));
  studio.transport.editChunkButton.click();
  assert.equal(editor.state.boxes[0].patches.length, 1);
  assert.equal(editor.state.boxes[0].patches[0].in_frame, 42);
  assert.equal(editor.state.boxes[0].patches[0].out_frame, 82);
  assert.equal(editor.state.boxes[0].patches[0].snapped_start, 39);
  assert.equal(editor.state.boxes[0].patches[0].snapped_end, 85);
  assert.equal(studio.inspectorTarget.kind, 'patch');
  assert.equal(studio.inspectorTarget.boxId, 'a');
  assert.equal(studio.inspectorTarget.patchId, editor.state.boxes[0].patches[0].id);
  assert.equal(queued.length, 0, 'Edit Chunk must NEVER auto-queue GPU');

  // Alt+X clears range
  studio.key(makeKeyEvent('x', studio.root, { altKey: true }));
  assert.equal(editor.activeRange(), null);

  // 2) Cross-cut [100, 145) spans seam (0, 1) -> routes Edit range to Bridge inspector for seam (0, 1)
  editor.setRange(100, 145);
  const seamBracket = findAll(editor.trackEl, (n) => n.classList?.contains?.('h3ct-range-bracket') && n.classList?.contains?.('seam'))[0];
  assert.ok(seamBracket, 'cross-cut selection renders seam bracket');
  assert.match(seamBracket.title, /Edit range opens Bridge settings/);
  assert.doesNotMatch(seamBracket.title, /Edit Chunk/);
  studio.transport.editChunkButton.click();
  assert.equal(editor.selected, 1, 'cross-cut Edit Chunk selects clip i+1');
  assert.equal(editor.activeTab, 'box', 'cross-cut Edit Chunk opens Settings tab containing Bridge panel');
  assert.equal(studio.inspectorTarget.kind, 'clip');
  assert.equal(editor.bridgeDetails.open, true, 'Bridge section is opened for seam (0, 1)');
  assert.ok(editor.state.bridges?.some((b) => b.before === 'b'), 'draft bridge created for seam (0, 1) with zero GPU queue');
  assert.equal(queued.length, 0, 'Bridge routing must NEVER auto-queue GPU');

  studio.giveBack();
  editor.destroy();
});

test('Rendered trim handles mutate trim_in/trim_out (not box.frames), Shift+Drag Slip/Slide works, and unrendered clips resize box.frames', async () => {
  const tracks = await import('../../web/h3c_tracks.mjs');
  const doc = {
    version: 1,
    requires: [tracks.FEATURE],
    tracks: [{ id: 'v1', type: 'video', name: 'Video 1' }],
    boxes: [
      { id: 'a', track: 'v1', start: 0, frames: 124, cut: true, prompt: 'Rendered A.', seed: 1 },
      { id: 'b', track: 'v1', start: 124, frames: 68, cut: false, prompt: 'Rendered B.', seed: 2 },
      { id: 'c', track: 'v1', start: 192, frames: 56, cut: true, prompt: 'Unrendered C.', seed: 3 },
    ],
  };
  const { studio, editor } = await makeStudioHarness(doc, {
    status: {
      ok: true,
      message: 'done',
      boxes: [
        { id: 'a', status: 'done', video: { file: { filename: 'a.mp4', v: 'T1' }, frames: 124, fps: 24 } },
        { id: 'b', status: 'done', video: { file: { filename: 'b.mp4', v: 'T2' }, frames: 68, fps: 24 } },
        { id: 'c', status: 'next' },
      ],
    },
  });

  editor.trackEditor.expanded = true;
  editor.span = 300;
  editor.renderTrack();
  const trackRow = findAll(editor.trackEditor.rows, (n) => n.dataset?.track === 'v1')[0];
  const body = findAll(trackRow, (n) => n.classList?.contains?.('h3ct-track-body'))[0];
  body._rect = { left: 0, top: 0, width: 300, height: 48 }; // 1px = 1 frame

  const clipA = findAll(body, (n) => n.getAttribute?.('aria-label') === 'Clip 1')[0];
  const leftHandleA = findAll(clipA, (n) => n.classList?.contains?.('left'))[0];
  const rightHandleA = findAll(clipA, (n) => n.classList?.contains?.('right'))[0];
  assert.ok(leftHandleA, 'rendered clip must expose left trim handle');
  assert.ok(rightHandleA, 'rendered clip must expose right trim handle');

  // Drag left handle of A right by +20px -> trim_in = 20, start = 20, box.frames stays 124!
  leftHandleA.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 1, clientX: 0, preventDefault() {}, stopPropagation() {} });
  clipA.dispatchEvent({ type: 'pointermove', pointerId: 1, clientX: 20 });
  clipA.dispatchEvent({ type: 'pointerup', pointerId: 1, clientX: 20 });
  assert.equal(editor.state.boxes[0].frames, 124, 'trim must NEVER mutate box.frames');
  assert.equal(editor.state.boxes[0].trim_in, 20);
  assert.equal(editor.state.boxes[0].start, 20, 'tracks-mode left-trim advances box.start by Δtrim_in');
  assert.equal(editor.state.boxes[1].cut, false, 'B2: trim must NEVER flip following clip to cut');

  // Drag right handle of A left by -14px -> trim_out = 110
  const clipA2 = findAll(editor.trackEditor.rows, (n) => n.dataset?.track === 'v1')
    .flatMap((r) => findAll(r, (n) => n.getAttribute?.('aria-label') === 'Clip 1'))[0];
  const body2 = clipA2.parentNode;
  body2._rect = { left: 0, top: 0, width: 300, height: 48 };
  const rightHandleA2 = findAll(clipA2, (n) => n.classList?.contains?.('right'))[0];
  rightHandleA2.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 2, clientX: 124, preventDefault() {}, stopPropagation() {} });
  clipA2.dispatchEvent({ type: 'pointermove', pointerId: 2, clientX: 110 });
  clipA2.dispatchEvent({ type: 'pointerup', pointerId: 2, clientX: 110 });
  assert.equal(editor.state.boxes[0].trim_out, 110);
  assert.equal(editor.state.boxes[0].frames, 124);

  // Shift+Drag on trimmed clip A body slips window by -10 -> [10, 100), start stays 20!
  const clipA3 = findAll(editor.trackEditor.rows, (n) => n.dataset?.track === 'v1')
    .flatMap((r) => findAll(r, (n) => n.getAttribute?.('aria-label') === 'Clip 1'))[0];
  clipA3.parentNode._rect = { left: 0, top: 0, width: 300, height: 48 };
  clipA3.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 3, clientX: 60, shiftKey: true, preventDefault() {}, stopPropagation() {} });
  clipA3.dispatchEvent({ type: 'pointermove', pointerId: 3, clientX: 50, shiftKey: true });
  clipA3.dispatchEvent({ type: 'pointerup', pointerId: 3, clientX: 50, shiftKey: true });
  assert.equal(editor.state.boxes[0].trim_in, 10);
  assert.equal(editor.state.boxes[0].trim_out, 100);
  assert.equal(editor.state.boxes[0].start, 20, 'Slip keeps box.start constant');

  // Re-abut A and B ([10, 114) at start 20 -> ends at 124 where B starts) and Slide seam via Shift+Drag on seam
  editor.state.boxes[0].trim_out = 114; // start 20 + visible 104 = 124
  editor.state.boxes[1].trim_in = 10;
  editor.state.boxes[1].start = 124;
  editor.renderTrack();
  const v1Row = findAll(editor.trackEditor.rows, (n) => n.dataset?.track === 'v1')[0];
  const v1Body = findAll(v1Row, (n) => n.classList?.contains?.('h3ct-track-body'))[0];
  v1Body._rect = { left: 0, top: 0, width: 300, height: 48 };
  const seamHandle = findAll(v1Body, (n) => n.classList?.contains?.('h3ct-seam-handle'))[0];
  assert.ok(seamHandle, 'shared seam between adjacent rendered clips must render seam handle');
  seamHandle.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 4, clientX: 124, shiftKey: true, preventDefault() {}, stopPropagation() {} });
  seamHandle.dispatchEvent({ type: 'pointermove', pointerId: 4, clientX: 130, shiftKey: true });
  seamHandle.dispatchEvent({ type: 'pointerup', pointerId: 4, clientX: 130, shiftKey: true });
  assert.equal(editor.state.boxes[0].trim_out, 120);
  assert.equal(editor.state.boxes[1].trim_in, 16);
  assert.equal(editor.state.boxes[1].start, 130);
  assert.equal(editor.state.boxes[1].cut, false, 'Slide must not flip cut');

  // Unrendered clip C still resizes box.frames on right-handle drag
  const clipC = findAll(editor.trackEditor.rows, (n) => n.dataset?.track === 'v1')
    .flatMap((r) => findAll(r, (n) => n.getAttribute?.('aria-label') === 'Clip 3'))[0];
  clipC.parentNode._rect = { left: 0, top: 0, width: 300, height: 48 };
  assert.equal(findAll(clipC, (n) => n.classList?.contains?.('left')).length, 0, 'unrendered clip has no left trim handle');
  const handleC = findAll(clipC, (n) => n.classList?.contains?.('h3ct-handle'))[0];
  handleC.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 5, clientX: 248, preventDefault() {}, stopPropagation() {} });
  clipC.dispatchEvent({ type: 'pointermove', pointerId: 5, clientX: 265, shiftKey: true });
  clipC.dispatchEvent({ type: 'pointerup', pointerId: 5, clientX: 265, shiftKey: true });
  assert.equal(editor.state.boxes[2].frames, 73, 'unrendered clip right-drag still resizes box.frames on grid');

  studio.giveBack();
  editor.destroy();
});

test('Ruler Markers (M, click seek, drag, snap target), Multi-Select + Grouped Move + Ripple vs Lift (Shift+Delete) Delete, and Soft seam_warnings CTAs', async () => {
  const tracks = await import('../../web/h3c_tracks.mjs');
  const { snapPlacement } = await import('../../web/h3c_track_editor.mjs');
  const doc = {
    version: 1,
    requires: [tracks.FEATURE],
    tracks: [{ id: 'v1', type: 'video', name: 'Video 1' }],
    boxes: [
      { id: 'a', track: 'v1', start: 0, frames: 56, cut: true, prompt: 'A.', seed: 1 },
      { id: 'b', track: 'v1', start: 56, frames: 51, cut: false, prompt: 'B.', seed: 2 },
      { id: 'c', track: 'v1', start: 107, frames: 56, cut: true, prompt: 'C.', seed: 3 },
      { id: 'd', track: 'v1', start: 163, frames: 56, cut: true, prompt: 'D.', seed: 4 },
    ],
  };
  const { studio, editor, queued } = await makeStudioHarness(doc, {
    status: {
      ok: true,
      message: 'done',
      seam_warnings: [{
        box: 'b',
        index: 2,
        kind: 'tail_changed',
        previous: 'a',
        previous_index: 1,
        reversible: true,
        actions: ['keep_as_cut', 'insert_bridge', 'rerender_from_here'],
        message: "Box 1's closing footage changed since box 2 continued it.",
      }],
      boxes: [
        { id: 'a', status: 'done', video: { file: { filename: 'a.mp4', v: 'T1' }, frames: 56, fps: 24 } },
        {
          id: 'b',
          status: 'done',
          video: { file: { filename: 'b.mp4', v: 'T2' }, frames: 51, fps: 24 },
          seam_warnings: [{
            kind: 'tail_changed',
            previous: 'a',
            previous_index: 1,
            reversible: true,
            actions: ['keep_as_cut', 'insert_bridge', 'rerender_from_here'],
            message: "Box 1's closing footage changed since box 2 continued it.",
          }],
        },
        { id: 'c', status: 'done', video: { file: { filename: 'c.mp4', v: 'T3' }, frames: 56, fps: 24 } },
        { id: 'd', status: 'done', video: { file: { filename: 'd.mp4', v: 'T4' }, frames: 56, fps: 24 } },
      ],
    },
  });
  document.activeElement = studio.root;

  // 1) Ruler Markers: M adds marker, renders on ruler, click seeks, marker is snap target
  editor.setPlayhead(72);
  studio.key(makeKeyEvent('m', studio.root));
  assert.equal(editor.state.markers.length, 1);
  assert.equal(editor.state.markers[0].frame, 72);
  const markerNodes = findAll(editor.rulerEl, (n) => n.classList?.contains?.('h3ct-marker'));
  assert.equal(markerNodes.length, 1);
  const seeks = [];
  studio.root.addEventListener('h3c-seek', (e) => seeks.push(e.detail.frame));
  markerNodes[0].click();
  assert.equal(seeks.at(-1), 72, 'clicking marker seeks to exact marker frame');
  const snapped = snapPlacement(editor.state, { id: 'c', track: 'v1', start: 70, end: 126, tolerance: 4 });
  assert.equal(snapped.start, 72, 'snapPlacement snaps to ruler markers');

  // 2) Reversible soft seam_warnings banner with 3 one-click CTAs
  assert.ok(editor.seamBannerEl && !editor.seamBannerEl.hidden, 'soft seam_warnings banner must be visible');
  const bannerButtons = findAll(editor.seamBannerEl, (n) => n.tagName === 'BUTTON');
  const keepCutBtn = bannerButtons.find((b) => /Keep as Cut/i.test(b.textContent));
  const insertBridgeBtn = bannerButtons.find((b) => /Insert Bridge/i.test(b.textContent));
  const rerenderBtn = bannerButtons.find((b) => /Re-render from clip 2/i.test(b.textContent));
  assert.ok(keepCutBtn, 'banner must have Keep as Cut CTA');
  assert.ok(insertBridgeBtn, 'banner must have Insert Bridge CTA');
  assert.ok(rerenderBtn, 'banner must have Re-render from clip 2 CTA');

  // Test Keep as Cut CTA (growing b from 51f continuing to 56f cut pushes c/d right with zero overlap)
  keepCutBtn.click();
  assert.equal(editor.state.boxes[1].cut, true);
  assert.equal(editor.state.boxes[1].frames, 56);
  assert.equal(editor.state.boxes[2].start, 112);
  tracks.validate(editor.state);
  // Restore cut: false and original starts, then test Insert Bridge CTA (zero GPU queue)
  editor.state.boxes[1].cut = false;
  editor.state.boxes[2].start = 107;
  editor.state.boxes[3].start = 163;
  editor.commit();
  editor.setStatus(editor.lastGoodStatus);
  const insertBtn2 = findAll(editor.seamBannerEl, (n) => n.tagName === 'BUTTON' && /Insert Bridge/i.test(n.textContent))[0];
  insertBtn2.click();
  assert.equal(editor.state.boxes[1].cut, true);
  assert.ok(editor.state.bridges?.some((br) => br.before === 'b'));
  assert.equal(queued.length, 0, 'Insert Bridge CTA must not auto-queue GPU');
  tracks.validate(editor.state);
  // Restore and test Re-render from clip 2 CTA
  editor.state.bridges = [];
  editor.state.boxes[1].cut = false;
  editor.state.boxes[2].start = 107;
  editor.state.boxes[3].start = 163;
  editor.commit();
  editor.setStatus(editor.lastGoodStatus);
  const rerenderBtn2 = findAll(editor.seamBannerEl, (n) => n.tagName === 'BUTTON' && /Re-render from clip 2/i.test(n.textContent))[0];
  rerenderBtn2.click();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(queued.length, 1, 'Re-render from clip 2 CTA queues clip 2');
  assert.equal(queued[0][1], 2);

  // 3) Multi-select: Ctrl+Click & Shift+Click, grouped Move, Lift Delete (Shift+Delete) vs Ripple Delete (Delete)
  editor.select(0);
  assert.deepEqual([...editor.selectedIds], ['a']);
  editor.selectClip(2, { ctrlKey: true });
  assert.deepEqual(new Set(editor.selectedIds), new Set(['a', 'c']));
  editor.selectClip(0);
  editor.selectClip(2, { shiftKey: true });
  assert.deepEqual(new Set(editor.selectedIds), new Set(['a', 'b', 'c']));

  // Lift Delete (Shift+Delete) on clip b leaves gap [56, 107) — clip c stays at start=107
  editor.select(1);
  studio.key(makeKeyEvent('Delete', studio.root, { shiftKey: true }));
  assert.deepEqual(editor.state.boxes.map((x) => x.id), ['a', 'c', 'd']);
  assert.equal(editor.state.boxes[1].start, 107, 'Shift+Delete Lift Delete must leave gap without shifting trailing clips');

  // Ripple Delete (Delete) on clip c shifts clip d left by c's visible frames (56) -> 163 - 56 = 107
  editor.select(1); // 'c'
  studio.key(makeKeyEvent('Delete', studio.root));
  assert.deepEqual(editor.state.boxes.map((x) => x.id), ['a', 'd']);
  assert.equal(editor.state.boxes[1].start, 107, 'Plain Delete Ripple Delete must shift trailing clips left to close gap');

  // Grouped multi-select move in tracks mode: select both 'a' (0) and 'd' (107), shift both by +10 -> 10 and 117
  editor.select(0);
  editor.selectClip(1, { ctrlKey: true });
  assert.deepEqual(new Set(editor.selectedIds), new Set(['a', 'd']));
  editor.trackEditor.moveGroup(10);
  assert.equal(editor.state.boxes[0].start, 10);
  assert.equal(editor.state.boxes[1].start, 117);

  // Marquee drag on empty video track body selects intersected clips
  editor.trackEditor.expanded = true;
  editor.span = 300;
  editor.renderTrack();
  const v1Body2 = findAll(
    findAll(editor.trackEditor.rows, (n) => n.dataset?.track === 'v1')[0],
    (n) => n.classList?.contains?.('h3ct-track-body'),
  )[0];
  v1Body2._rect = { left: 0, top: 0, width: 300, height: 48 };
  editor.select(0);
  assert.deepEqual([...editor.selectedIds], ['a']);
  v1Body2.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 21, clientX: 5, target: v1Body2, preventDefault() {}, stopPropagation() {} });
  v1Body2.dispatchEvent({ type: 'pointermove', pointerId: 21, clientX: 150 });
  v1Body2.dispatchEvent({ type: 'pointerup', pointerId: 21, clientX: 150 });
  assert.deepEqual(new Set(editor.selectedIds), new Set(['a', 'd']), 'marquee drag on empty lane selects intersected clips');

  // Deleting clip b above removed the orphaned marker at f72; add a fresh marker to test drag, rename, and delete
  assert.equal(editor.state.markers, undefined, 'deleting clip b removes its orphaned marker');
  editor.addOrEditMarkerAt(72, { label: 'Beat 1' });
  // Marker drag updates marker.frame and M renames / deletes cleanly
  editor.rulerEl._rect = { left: 0, top: 0, width: 300, height: 16 };
  editor.rulerBody._rect = { left: 0, top: 0, width: 300, height: 16 };
  const pin = findAll(editor.rulerEl, (n) => n.classList?.contains?.('h3ct-marker'))[0];
  pin.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 22, clientX: 72, preventDefault() {}, stopPropagation() {} });
  pin.dispatchEvent({ type: 'pointermove', pointerId: 22, clientX: 110 });
  pin.dispatchEvent({ type: 'pointerup', pointerId: 22, clientX: 110 });
  assert.equal(editor.state.markers[0].frame, 110, 'dragging marker updates marker.frame');
  editor.addOrEditMarkerAt(110, { label: 'Beat 2' });
  assert.equal(editor.state.markers[0].label, 'Beat 2');
  editor.addOrEditMarkerAt(110, { label: '' });
  assert.equal(editor.state.markers, undefined, 'empty rename removes marker');

  studio.giveBack();
  editor.destroy();
});

test('S Razor Split, Branch, Freeze, Delete active patch, legacy trim/slip/slide, and Continue cross-cut non-mutation', async () => {
  const doc = {
    version: 1,
    boxes: [
      { id: 'a', frames: 124, cut: true, prompt: 'Scene A.', seed: 1 },
      { id: 'b', frames: 68, cut: false, prompt: 'Continue B.', seed: 2 },
    ],
  };
  const { studio, editor, queued } = await makeStudioHarness(doc, {
    status: {
      ok: true,
      message: 'done',
      boxes: [
        { id: 'a', status: 'done', video: { file: { filename: 'a.mp4', v: 'TAKE_A' }, frames: 124, fps: 24 } },
        { id: 'b', status: 'done', video: { file: { filename: 'b.mp4', v: 'TAKE_B' }, frames: 68, fps: 24 } },
      ],
    },
  });
  document.activeElement = studio.root;

  // Cross-cut across a Continue seam must NEVER silently mutate clip 2 to cut: true (B2)
  editor.setRange(100, 140);
  const seamRoute = editor.editChunkFromRange();
  assert.equal(seamRoute.routed, 'bridge');
  assert.equal(editor.state.boxes[1].cut, false, 'B2: cross-cut Edit Chunk must NOT silently flip Continue clip to Cut');
  assert.equal(queued.length, 0);
  editor.clearRange();

  // Delete key while inspecting a patch deletes ONLY the patch (not the clip)
  editor.setRange(39, 85);
  editor.editChunkFromRange();
  assert.equal(studio.inspectorTarget.kind, 'patch');
  assert.equal(editor.state.boxes[0].patches.length, 1);
  studio.key(makeKeyEvent('Delete', studio.root));
  assert.equal(editor.state.boxes[0].patches, undefined, 'Delete on patch inspector removes patch');
  assert.equal(editor.state.boxes.length, 2, 'Delete on patch inspector preserves clips');
  assert.equal(studio.inspectorTarget.kind, 'clip');
  editor.clearRange();

  // S key performs non-destructive Razor Split at playhead frame 50 -> right half pins source_take = TAKE_A
  editor.setPlayhead(50);
  studio.key(makeKeyEvent('s', studio.root));
  assert.equal(editor.state.boxes.length, 3);
  assert.equal(editor.state.boxes[0].trim_out, 50);
  assert.equal(editor.state.boxes[1].trim_in, 50);
  assert.equal(editor.state.boxes[1].source_take, 'TAKE_A');
  assert.equal(editor.state.boxes[2].cut, false, 'B2: split must preserve downstream Continue');

  // Freeze button inserts 24f CPU freeze hold clip
  editor.setPlayhead(70);
  studio.transport.freezeButton.click();
  const freezeClip = editor.state.boxes.find((b) => b.freeze);
  assert.ok(freezeClip, 'Freeze inserts a CPU freeze-frame hold clip');
  assert.equal(freezeClip.freeze.source_take, 'TAKE_A');
  assert.equal(freezeClip.freeze.frames, 24);

  // Branch button trims to zero-VAE carry end and inserts a cut:false continuing clip
  const beforeCount = editor.state.boxes.length;
  editor.setPlayhead(30);
  studio.transport.branchButton.click();
  assert.equal(editor.state.boxes.length, beforeCount + 1);
  assert.equal(editor.state.boxes[0].trim_out, 22, 'Branch snaps 30 down to 17*1+5 = 22');
  assert.equal(editor.state.boxes[1].cut, false, 'Branch inserts continuing clip');

  // Legacy trackEl rendered trim handles & sequential grouped move
  editor.trackEl._rect = { left: 0, top: 0, width: 400, height: 54 };
  editor.span = 400;
  editor.renderTrack();
  const leftHandles = findAll(editor.trackEl, (n) => n.classList?.contains?.('h3ct-handle') && n.classList?.contains?.('left'));
  assert.ok(leftHandles.length >= 1, 'legacy trackEl renders left trim handles on rendered clips');

  // Sequential multi-select grouped move
  const idsBefore = editor.state.boxes.map((b) => b.id);
  editor.select(0);
  editor.selectClip(1, { ctrlKey: true });
  editor.move(1);
  assert.equal(editor.state.boxes[1].id, idsBefore[0]);
  assert.equal(editor.state.boxes[2].id, idsBefore[1]);

  studio.giveBack();
  editor.destroy();
});

test('Fix Round 1 (#1, #2, #6, #8): seam handle non-Shift trims instead of marquee, live Shift+Slip after trim, pointercancel reverts, and beat snapping obeys audioLanes.snapping', async () => {
  const doc = {
    version: 1,
    boxes: [
      { id: 'a', frames: 73, cut: true, prompt: 'Clip A.', seed: 1 },
      { id: 'b', frames: 73, cut: true, prompt: 'Clip B.', seed: 2 },
    ],
  };
  const { studio, editor, host } = await makeStudioHarness(doc, {
    status: {
      ok: true,
      message: 'Ready',
      boxes: [
        { id: 'a', status: 'done', video: { file: { filename: 'a.mp4', v: 'T1' } } },
        { id: 'b', status: 'done', video: { file: { filename: 'b.mp4', v: 'T2' } } },
      ],
    },
  });
  const saves = [];
  const origWrite = host.write.bind(host);
  host.write = (v) => { saves.push(v); origWrite(v); };

  // Width matches defaultSpan() -> 1px = 1 frame
  const legacySpan = editor.defaultSpan();
  editor.trackEl._rect = { left: 0, top: 0, width: legacySpan, height: 54 };
  editor.renderTrack();

  // #1 Critical: non-Shift drag on .h3ct-seam-handle triggers trim (NOT marquee!)
  const seam = findAll(editor.trackEl, (n) => n.classList?.contains?.('h3ct-seam-handle'))[0];
  assert.ok(seam, 'legacy seam handle renders between adjacent rendered clips');
  seam._rect = { left: 68, top: 4, width: 10, height: 46 }; // center = 73
  // Left side of seam (clientX=70 < 73) trims left clip's trim_out
  seam.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 30, clientX: 70, shiftKey: false, preventDefault() {}, stopPropagation() {} });
  editor.trackEl.dispatchEvent({ type: 'pointermove', pointerId: 30, clientX: 60, shiftKey: false });
  editor.trackEl.dispatchEvent({ type: 'pointerup', pointerId: 30, clientX: 60, shiftKey: false });
  assert.equal(editor.state.boxes[0].trim_out, 63, '#1: non-Shift left-side drag on seam handle trims left clip trim_out');
  assert.equal(editor.state.boxes[0].frames, 73, '#1: box.frames remains untouched');
  assert.equal(findAll(editor.trackEl, (n) => n.classList?.contains?.('h3ct-marquee')).length, 0, '#1: no marquee started');

  // Right side of seam (clientX=65 >= 63 after trim) trims right clip's trim_in
  const seam2 = findAll(editor.trackEl, (n) => n.classList?.contains?.('h3ct-seam-handle'))[0];
  seam2._rect = { left: 58, top: 4, width: 10, height: 46 }; // center = 63
  seam2.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 31, clientX: 65, shiftKey: false, preventDefault() {}, stopPropagation() {} });
  editor.trackEl.dispatchEvent({ type: 'pointermove', pointerId: 31, clientX: 75, shiftKey: false });
  editor.trackEl.dispatchEvent({ type: 'pointerup', pointerId: 31, clientX: 75, shiftKey: false });
  assert.equal(editor.state.boxes[1].trim_in, 10, '#1: non-Shift right-side drag on seam handle trims right clip trim_in');

  // #2 Important: Clip 0 started untrimmed, was trimmed in-place keeping the DOM node under replaceChanged.
  // Shift+Drag Slip on Clip 0 body MUST now work (not closed over stale false||false)!
  const clipAEl = findAll(editor.trackEl, (n) => n.classList?.contains?.('h3ct-box'))[0];
  const prevTrimOut = editor.state.boxes[0].trim_out; // 63 (trim_in=0, visible=63)
  clipAEl.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 32, clientX: 30, shiftKey: true, preventDefault() {}, stopPropagation() {} });
  editor.trackEl.dispatchEvent({ type: 'pointermove', pointerId: 32, clientX: 35, shiftKey: true });
  editor.trackEl.dispatchEvent({ type: 'pointerup', pointerId: 32, clientX: 35, shiftKey: true });
  assert.equal(editor.state.boxes[0].trim_in, 5, '#2: live Shift+Drag slip works after clip transitions untrimmed -> trimmed');
  assert.equal(editor.state.boxes[0].trim_out, prevTrimOut + 5, '#2: visible duration preserved on slip');

  // #6 Important: pointercancel in legacy trimStart, slipStart, slideStart, marqueeStart reverts without committing
  const savesBeforeCancel = saves.length;
  const trimInSnap = editor.state.boxes[0].trim_in;
  const trimOutSnap = editor.state.boxes[0].trim_out;
  const clipBInSnap = editor.state.boxes[1].trim_in;
  const leftHandleA = findAll(clipAEl, (n) => n.classList?.contains?.('h3ct-handle') && n.classList?.contains?.('left'))[0];
  leftHandleA.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 33, clientX: 10, shiftKey: false, preventDefault() {}, stopPropagation() {} });
  editor.trackEl.dispatchEvent({ type: 'pointermove', pointerId: 33, clientX: 22, shiftKey: false });
  editor.trackEl.dispatchEvent({ type: 'pointercancel', pointerId: 33, clientX: 22, shiftKey: false });
  assert.equal(editor.state.boxes[0].trim_in, trimInSnap, '#6: pointercancel on trimStart reverts trim_in');
  assert.equal(saves.length, savesBeforeCancel, '#6: pointercancel on trimStart must not commit');

  clipAEl.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 34, clientX: 30, shiftKey: true, preventDefault() {}, stopPropagation() {} });
  editor.trackEl.dispatchEvent({ type: 'pointermove', pointerId: 34, clientX: 34, shiftKey: true });
  editor.trackEl.dispatchEvent({ type: 'pointercancel', pointerId: 34, clientX: 34, shiftKey: true });
  assert.equal(editor.state.boxes[0].trim_in, trimInSnap, '#6: pointercancel on slipStart reverts trim_in');
  assert.equal(editor.state.boxes[0].trim_out, trimOutSnap, '#6: pointercancel on slipStart reverts trim_out');
  assert.equal(saves.length, savesBeforeCancel, '#6: pointercancel on slipStart must not commit');

  const seamCancel = findAll(editor.trackEl, (n) => n.classList?.contains?.('h3ct-seam-handle'))[0];
  seamCancel.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 35, clientX: 63, shiftKey: true, preventDefault() {}, stopPropagation() {} });
  editor.trackEl.dispatchEvent({ type: 'pointermove', pointerId: 35, clientX: 60, shiftKey: true });
  editor.trackEl.dispatchEvent({ type: 'pointercancel', pointerId: 35, clientX: 60, shiftKey: true });
  assert.equal(editor.state.boxes[0].trim_out, trimOutSnap, '#6: pointercancel on slideStart reverts left.trim_out');
  assert.equal(editor.state.boxes[1].trim_in, clipBInSnap, '#6: pointercancel on slideStart reverts right.trim_in');
  assert.equal(saves.length, savesBeforeCancel, '#6: pointercancel on slideStart must not commit');

  editor.select(0);
  editor.trackEl.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 36, clientX: 1, target: editor.trackEl, preventDefault() {}, stopPropagation() {} });
  editor.trackEl.dispatchEvent({ type: 'pointermove', pointerId: 36, clientX: 120 });
  editor.trackEl.dispatchEvent({ type: 'pointercancel', pointerId: 36, clientX: 120 });
  assert.deepEqual([...editor.selectedIds], ['a'], '#6: pointercancel on marqueeStart does not alter selection');

  // #8 Important: nearestSnapPoint obeys audioLanes.snapping for beats while keeping markers active
  editor.audioLanes.beatFrames = () => [48];
  editor.state.markers = [{ id: 'm1', frame: 80, label: 'M1', color: '#f0c674' }];
  editor.audioLanes.snapInput.checked = false;
  assert.equal(editor.audioLanes.snapping, false);
  assert.equal(editor.nearestSnapPoint(46, 5), null, '#8: beats ignored when audioLanes.snapping is false');
  assert.equal(editor.nearestSnapPoint(78, 5), 80, '#8: markers still snap when audioLanes.snapping is false');
  editor.audioLanes.snapInput.checked = true;
  assert.equal(editor.audioLanes.snapping, true);
  assert.equal(editor.nearestSnapPoint(46, 5), 48, '#8: beats snap when audioLanes.snapping is true');

  studio.giveBack();
  editor.destroy();
});

test('Fix Round 1 (#1 tracks, #3, #4, #5): TrackEditor slideDrag preserves left clip left, zero-move pointerup keeps DOM attached for Shift/Ctrl+Click, and Space toggles playback on focused clip', async () => {
  const doc = {
    version: 1,
    tracks: [{ id: 'v1', type: 'video', name: 'Video 1' }],
    boxes: [
      { id: 'a', track: 'v1', start: 0, frames: 73, trim_out: 60, cut: true, prompt: 'A.', seed: 1 },
      { id: 'b', track: 'v1', start: 60, frames: 73, trim_in: 10, cut: true, prompt: 'B.', seed: 2 },
    ],
  };
  const { studio, editor } = await makeStudioHarness(doc, {
    status: {
      ok: true,
      message: 'Ready',
      boxes: [
        { id: 'a', status: 'done', video: { file: { filename: 'a.mp4', v: 'T1' } } },
        { id: 'b', status: 'done', video: { file: { filename: 'b.mp4', v: 'T2' } } },
      ],
    },
  });
  const stageVideo = studio.activeVideo();
  assert.ok(stageVideo, 'stage video is mounted');

  editor.trackEditor.expanded = true;
  editor.span = 123;
  editor.renderTrack();

  const v1Row = findAll(editor.trackEditor.rows, (n) => n.dataset?.track === 'v1')[0];
  const v1Body = findAll(v1Row, (n) => n.classList?.contains?.('h3ct-track-body'))[0];
  v1Body._rect = { left: 0, top: 0, width: 123, height: 48 };

  const clipA = findAll(v1Body, (n) => n.dataset?.boxId === 'a')[0];
  const clipB = findAll(v1Body, (n) => n.dataset?.boxId === 'b')[0];
  assert.ok(clipA && clipB);

  // #4 Important: zero-movement pointerdown + pointerup keeps v1Row & clipB attached so Shift+Click fires cleanly
  clipB.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 40, clientX: 80, shiftKey: true, preventDefault() {}, stopPropagation() {} });
  clipB.dispatchEvent({ type: 'pointerup', pointerId: 40, clientX: 80, shiftKey: true });
  assert.ok(v1Row.parentNode === editor.trackEditor.rows, '#4: zero-move pointerup must NOT detach/re-render track rows before click');
  assert.equal(clipB.isConnected, true, '#4: clipB stays connected in DOM for browser click dispatch');
  clipB.dispatchEvent({ type: 'click', button: 0, shiftKey: true, preventDefault() {}, stopPropagation() {} });
  assert.deepEqual(new Set(editor.selectedIds), new Set(['a', 'b']), '#4: Shift+Click works on expanded track lanes');

  // #5 Important: focused clip keydown must NOT swallow Space (bubbles to Studio.key -> play/pause), while Enter still selects
  editor.renderTrack();
  const v1BodyAfter = findAll(
    findAll(editor.trackEditor.rows, (n) => n.dataset?.track === 'v1')[0],
    (n) => n.classList?.contains?.('h3ct-track-body'),
  )[0];
  const clipBAfter = findAll(v1BodyAfter, (n) => n.dataset?.boxId === 'b')[0];
  document.activeElement = clipBAfter;
  const activeVideo1 = studio.activeVideo();
  activeVideo1.paused = true;
  let reachedParent = false;
  const onParentKey = () => { reachedParent = true; };
  v1BodyAfter.addEventListener('keydown', onParentKey);
  clipBAfter.dispatchEvent(makeKeyEvent(' ', clipBAfter));
  v1BodyAfter.removeEventListener('keydown', onParentKey);
  assert.equal(reachedParent, true, '#5: Space bubbles past focused TrackEditor clip without stopPropagation');
  assert.equal(activeVideo1.paused, false, '#5: Space bubbles from focused clip to Studio.key and starts playback');

  // Verify Enter on focused clip still selects it
  editor.select(0);
  const clipBForEnter = findAll(
    findAll(editor.trackEditor.rows, (n) => n.dataset?.track === 'v1')[0],
    (n) => n.dataset?.boxId === 'b',
  )[0];
  clipBForEnter.dispatchEvent(makeKeyEvent('Enter', clipBForEnter));
  assert.equal(editor.selected, 1, '#5: Enter still activates focused clip selection');

  // Also verify legacy .h3ct-box does not swallow Space
  const activeVideo2 = studio.activeVideo();
  activeVideo2.paused = true;
  const legacyBox = findAll(editor.trackEl, (n) => n.classList?.contains?.('h3ct-box'))[0];
  if (legacyBox) {
    document.activeElement = legacyBox;
    let reachedLegacyParent = false;
    const onLegacyKey = () => { reachedLegacyParent = true; };
    editor.trackEl.addEventListener('keydown', onLegacyKey);
    legacyBox.dispatchEvent(makeKeyEvent(' ', legacyBox));
    editor.trackEl.removeEventListener('keydown', onLegacyKey);
    assert.equal(reachedLegacyParent, true, '#5: legacy .h3ct-box keydown must not stopPropagation on Space');
    assert.equal(activeVideo2.paused, false, '#5: Space bubbles from focused legacy clip to Studio.key');
  }

  // #3 Important: Shift+Drag on left clip's right handle updates left width & right left/width without teleporting left clip left!
  v1BodyAfter._rect = { left: 0, top: 0, width: 123, height: 48 };
  const clipA2 = findAll(v1BodyAfter, (n) => n.dataset?.boxId === 'a')[0];
  const clipB2 = findAll(v1BodyAfter, (n) => n.dataset?.boxId === 'b')[0];
  const rightHandleA = findAll(clipA2, (n) => n.dataset?.trimEdge === 'right')[0];
  const initialLeftA = clipA2.style.left;
  rightHandleA.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 41, clientX: 60, shiftKey: true, preventDefault() {}, stopPropagation() {} });
  clipA2.dispatchEvent({ type: 'pointermove', pointerId: 41, clientX: 65, shiftKey: true });
  assert.equal(clipA2.style.left, initialLeftA, '#3: left clip style.left must NOT jump to right clip start during slideDrag');
  assert.notEqual(clipB2.style.left, '0%', '#3: right clip style.left moves with seam');
  clipA2.dispatchEvent({ type: 'pointerup', pointerId: 41, clientX: 65, shiftKey: true });
  assert.equal(editor.state.boxes[0].trim_out, 65, '#3: slideDrag committed left trim_out');
  assert.equal(editor.state.boxes[1].trim_in, 15, '#3: slideDrag committed right trim_in');
  assert.equal(editor.state.boxes[1].start, 65, '#3: slideDrag committed right start');

  // #1 Critical (tracks mode): non-Shift drag on tracks .h3ct-seam-handle delegates cleanly to trimDrag
  const v1Body3 = findAll(
    findAll(editor.trackEditor.rows, (n) => n.dataset?.track === 'v1')[0],
    (n) => n.classList?.contains?.('h3ct-track-body'),
  )[0];
  v1Body3._rect = { left: 0, top: 0, width: 123, height: 48 };
  const seamTracks = findAll(v1Body3, (n) => n.classList?.contains?.('h3ct-seam-handle'))[0];
  assert.ok(seamTracks);
  seamTracks._rect = { left: 60, top: 4, width: 10, height: 40 }; // center = 65
  const clipA3 = findAll(v1Body3, (n) => n.dataset?.boxId === 'a')[0];
  seamTracks.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 42, clientX: 62, shiftKey: false, preventDefault() {}, stopPropagation() {} });
  clipA3.dispatchEvent({ type: 'pointermove', pointerId: 42, clientX: 45, shiftKey: false });
  clipA3.dispatchEvent({ type: 'pointerup', pointerId: 42, clientX: 45, shiftKey: false });
  assert.equal(editor.state.boxes[0].trim_out, 48, '#1 tracks: non-Shift left-side drag on seam handle trims left clip trim_out');

  studio.giveBack();
  editor.destroy();
});

test('Fix Round 1 (#7 & Minors): playActiveRangeLoop selects range clip, range clear/edit stops/updates loop, Option+X, pause resets shuttle, single marker seek, locked-audio bridge mode, and transport CSS', async () => {
  const doc = {
    version: 1,
    boxes: [
      { id: 'a', frames: 73, cut: true, prompt: 'A.', seed: 1 },
      { id: 'b', frames: 73, cut: true, prompt: 'B.', seed: 2 },
    ],
  };
  const { studio, editor } = await makeStudioHarness(doc, {
    status: {
      ok: true,
      message: 'Ready',
      boxes: [
        { id: 'a', status: 'done', video: { file: { filename: 'a.mp4', v: 'T1' } } },
        { id: 'b', status: 'done', video: { file: { filename: 'b.mp4', v: 'T2' } } },
      ],
    },
  });
  let stageVideo = studio.activeVideo();
  assert.ok(stageVideo);

  // #7: playActiveRangeLoop selects cls.boxIndex when preferTake is true and editor.selected !== cls.boxIndex
  editor.select(0);
  studio.view = 'take';
  editor.fullLink.hidden = true;
  editor.setRange(80, 110); // strictly inside clip 1 ('b', [73, 146))
  studio.toggleLoop(true);
  assert.equal(editor.selected, 1, '#7: playActiveRangeLoop must select range clip before playing take');
  assert.ok(studio._clearRegionPlayback, '#7: active loop playback registered');

  // #7: modifying [In, Out] while loop active updates active region playback; clearing (Alt+X / Option+X) stops it
  const prevCleanup = studio._clearRegionPlayback;
  editor.setRangeOut(120);
  assert.notEqual(studio._clearRegionPlayback, prevCleanup, '#7: modifying range while loop is active re-syncs region loop');

  // Minor: macOS Option+X (key='≈', code='KeyX', altKey=true) clears range AND stops active loop!
  document.activeElement = studio.root;
  studio.key(makeKeyEvent('≈', studio.root, { altKey: true, code: 'KeyX' }));
  assert.equal(editor.activeRange(), null, 'Minor: macOS Option+X clears [In, Out] range');
  assert.equal(studio._clearRegionPlayback, null, '#7: clearing range stops active loop playback');

  // Minor: native <video> pause/ended resets positive shuttleSpeed to 0, and shuttle without video is a no-op
  stageVideo = studio.activeVideo();
  assert.ok(stageVideo);
  studio.shuttle(1);
  studio.shuttle(1);
  assert.equal(studio.shuttleSpeed, 2);
  stageVideo.paused = true;
  stageVideo.dispatchEvent({ type: 'pause' });
  assert.equal(studio.shuttleSpeed, 0, 'Minor: native video pause resets positive shuttleSpeed to 0');
  studio.shuttle(1);
  stageVideo.dispatchEvent({ type: 'ended' });
  assert.equal(studio.shuttleSpeed, 0, 'Minor: native video ended resets shuttleSpeed to 0');

  const origScreenChildren = [...studio.screen.children];
  studio.screen.replaceChildren();
  studio.shuttle(1);
  assert.equal(studio.shuttleSpeed, 0, 'Minor: shuttle(1) without a video does not leave shuttleSpeed non-zero');
  studio.screen.append(...origScreenChildren);

  // Minor: non-drag marker pointerdown+pointerup+click emits h3c-seek ONCE; Alt+click deletes with ZERO h3c-seek
  editor.addOrEditMarkerAt(50, { label: 'Cue' });
  const pin = findAll(editor.rulerEl, (n) => n.classList?.contains?.('h3ct-marker'))[0];
  const seeks = [];
  studio.root.addEventListener('h3c-seek', (e) => seeks.push(e.detail.frame));
  pin.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 50, clientX: 50, altKey: false, preventDefault() {}, stopPropagation() {} });
  pin.dispatchEvent({ type: 'pointerup', pointerId: 50, clientX: 50, altKey: false });
  pin.dispatchEvent({ type: 'click', button: 0, altKey: false, preventDefault() {}, stopPropagation() {} });
  assert.equal(seeks.length, 1, 'Minor: non-drag marker click emits h3c-seek exactly once');
  assert.equal(seeks[0], 50);

  seeks.length = 0;
  pin.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 51, clientX: 50, altKey: true, preventDefault() {}, stopPropagation() {} });
  pin.dispatchEvent({ type: 'pointerup', pointerId: 51, clientX: 50, altKey: true });
  pin.dispatchEvent({ type: 'click', button: 0, altKey: true, preventDefault() {}, stopPropagation() {} });
  assert.equal(seeks.length, 0, 'Minor: Alt+click marker delete must emit zero h3c-seek');
  assert.equal(editor.state.markers, undefined, 'Minor: Alt+click deletes marker');

  // Minor: insertBridgeAtSeam respects locked audio clips (uses zero-time 'edit' instead of time-inserting bridge)
  editor.state.audio_clips = [{ slot: 'audio1', file: 'voice.wav', enabled: true, locked: true, start: 0, source_start: 0, duration: 10 }];
  editor.state.boxes[1].cut = false;
  editor.insertBridgeAtSeam(1);
  const br = editor.state.bridges?.find((x) => x.before === 'b');
  assert.ok(br, 'insertBridgeAtSeam creates bridge');
  assert.equal(br.mode, 'edit', 'Minor: locked audio clip defaults bridge to zero-time edit mode');

  // Minor: transport stylesheet defines explicit [aria-pressed="true"] visual highlight
  const transportStyle = document.getElementById('h3c-transport-style');
  assert.match(transportStyle?.textContent ?? '', /\[aria-pressed="?true"?\]/, 'Minor: StageTransport CSS includes aria-pressed highlight');

  // Final Review M5: syncRangeLoopPlayback() must NOT cancel or hijack non-loop Play join playback
  editor.setRange(10, 80);
  editor.loopRange = true;
  studio.playRegion({ start: 1.0, end: 3.0, view: 'take', loop: false });
  assert.equal(studio._activeRangeLoopKey, null, 'M5: non-loop Play join must leave _activeRangeLoopKey null');
  const joinCleanup = studio._clearRegionPlayback;
  assert.ok(joinCleanup, 'M5: Play join installs a region playback cleanup');
  editor.setRangeOut(100); // triggers syncRangeLoopPlayback()
  assert.equal(studio._clearRegionPlayback, joinCleanup, 'M5: adjusting range during Play join must NOT cancel or hijack Play join');
  assert.equal(studio._activeRangeLoopKey, null, 'M5: Play join must not be converted into a range loop');
  joinCleanup();

  studio.giveBack();
  editor.destroy();
});

test('Final Review I6: TimelineHost.editStory wires standalone Generate Text expansion and TimelineEditor.editStory handles progress, success, empty, and error states', async () => {
  setupDom();
  const timelineJsSrc = readFileSync(new URL('../../web/h3c_timeline.js', import.meta.url), 'utf8');
  assert.doesNotMatch(
    timelineJsSrc,
    /Use Studio Story \(Outline \/ Expand \/ Update downstream\) to edit beats and clip prompts/,
    'I6: Phase A editStory throwing stub must be replaced with real in-place revision handler',
  );
  assert.match(timelineJsSrc, /async editStory\(/, 'I6: TimelineHost must define editStory method');
  assert.match(timelineJsSrc, /runStoryExpand\(/, 'I6: TimelineHost.editStory must delegate to runStoryExpand');

  const { TimelineEditor } = await import('../../web/h3c_timeline_editor.mjs');
  const doc = {
    version: 1,
    boxes: [{ id: 'b1', frames: 90, cut: true, prompt: 'Original alley shot.' }],
  };
  const calls = [];
  let impl;
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(v) { this.text = v; },
    context: () => 22,
    connected: () => ({ images: [], audios: [] }),
    viewUrl: (f) => `/view?filename=${f.filename}`,
    changed() {},
    hasTextGenerator: () => true,
    story: () => null,
    storyBusy: () => false,
    editStory: async (edit, onProgress) => {
      calls.push(edit);
      return impl(edit, onProgress);
    },
  };

  const editor = new TimelineEditor(host);
  assert.equal(editor.feedbackEl.hidden, false);

  // Empty feedback shows validation hint without calling host
  editor.feedbackInput.value = '   ';
  await editor.editStory({ kind: 'feedback', text: editor.feedbackInput.value, box: 'b1' });
  assert.equal(calls.length, 0);
  assert.match(editor.editMessage.textContent, /Type feedback/i);
  assert.equal(editor.feedbackButton.disabled, false);

  // Live revision with progress updates disables button mid-flight, clears input, and re-enables on done
  let release;
  let sawDisabledMidFlight = false;
  impl = async (edit, onProgress) => {
    sawDisabledMidFlight = editor.feedbackButton.disabled;
    onProgress?.({ progress: 'Rewriting Clip 1…' });
    await new Promise((r) => { release = r; });
    return { note: 'Clip 1 updated with rain.' };
  };
  editor.feedbackInput.value = 'Add rain and neon reflection.';
  const runPromise = editor.editStory({ kind: 'feedback', text: editor.feedbackInput.value, box: 'b1' });
  await Promise.resolve();
  assert.equal(sawDisabledMidFlight, true, 'feedbackButton must disable while revision is running');
  assert.equal(editor.editMessage.textContent, 'Rewriting Clip 1…');
  release();
  await runPromise;
  assert.equal(calls.length, 1);
  assert.equal(calls[0].box, 'b1');
  assert.equal(calls[0].text, 'Add rain and neon reflection.');
  assert.equal(editor.feedbackInput.value, '', 'Successful revision clears feedbackInput');
  assert.equal(editor.editMessage.textContent, 'Clip 1 updated with rain.');
  assert.equal(editor.feedbackButton.disabled, false, 'feedbackButton re-enables after completion');

  // Error preserves feedbackInput and re-enables button
  impl = async () => { throw new Error('Text generator offline.'); };
  editor.feedbackInput.value = 'Keep my draft on error.';
  await editor.editStory({ kind: 'feedback', text: editor.feedbackInput.value, box: 'b1' });
  assert.equal(editor.feedbackInput.value, 'Keep my draft on error.');
  assert.equal(editor.editMessage.textContent, 'Text generator offline.');
  assert.equal(editor.feedbackButton.disabled, false);

  editor.destroy();
});

test('Space play/pause is restricted to non-Focus Timeline views and passes through on Focus pages', async () => {
  const doc = {
    version: 1,
    boxes: [{ id: 'a', frames: 124, cut: true, prompt: 'Clip.', seed: 1 }],
  };
  const { studio } = await makeStudioHarness(doc, {
    status: {
      ok: true,
      full_video: { file: { filename: 'full.mp4', subfolder: '', type: 'output' } },
      full_video_clock: [[0, 124, 0, 1]],
      boxes: [{ id: 'a', status: 'done' }],
    },
  });
  const video = document.createElement('video');
  video.dataset.view = 'full';
  video.duration = 124 / 24;
  video.currentTime = 1.0;
  video.paused = true;
  studio.screen.replaceChildren(video);
  document.activeElement = studio.root;
  assert.equal(studio.activeVideo(), video);

  // On every Focus page (Story, Cast, Assets, Project settings), Space passes through without playing hidden video
  for (const focus of ['story', 'cast', 'assets', 'settings']) {
    video.paused = true;
    studio.focusPage = focus;
    const ev = makeKeyEvent(' ', studio.root);
    studio.key(ev);
    assert.equal(ev.defaultPrevented, false, `Space must pass through on Focus page '${focus}'`);
    assert.equal(video.paused, true, `Hidden video must stay paused on Focus page '${focus}'`);
  }

  // Back on Timeline view (focusPage === null), Space still toggles playback
  studio.focusPage = null;
  const playEv = makeKeyEvent(' ', studio.root);
  studio.key(playEv);
  assert.equal(playEv.defaultPrevented, true, 'Space must be handled on Timeline view');
  assert.equal(video.paused, false, 'Space starts playback on Timeline view');

  const pauseEv = makeKeyEvent(' ', studio.root);
  studio.key(pauseEv);
  assert.equal(pauseEv.defaultPrevented, true);
  assert.equal(video.paused, true, 'Space pauses playback on Timeline view');
});

test('Trimmed/split clip inspector shows visible length and queueBatchTarget commits visible frames & clears source_take (restoring on preflight cancel)', async () => {
  setupDom();
  const { TimelineEditor } = await import('../../web/h3c_timeline_editor.mjs');
  const model = await import('../../web/h3c_timeline_model.mjs');
  const doc = {
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'b1', frames: 150, exact: true, cut: true, trim_out: 75, seed: 10, prompt: 'Left half.' },
      { id: 'b2', frames: 150, exact: true, cut: true, trim_in: 75, source_take: '2026-12-04T07:00:00', source_box: 'b1', seed: 10, prompt: 'Right half.' },
    ],
  };
  let cancelPreflight = true;
  const queuedTimelines = [];
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(value) { this.text = value; },
    context: () => 39,
    connected: () => ({ images: [], audios: [] }),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    changed() {},
    preflight: async () => ({ cancelled: cancelPreflight, receipt: null }),
    queue: async () => { queuedTimelines.push(JSON.parse(host.text)); },
  };
  const editor = new TimelineEditor(host);

  // Inspector header & Settings frames input reflect trimmed 75 frames (3.13 s), not untrimmed 150 (6.25 s)
  assert.match(editor.titleEl.textContent, /3\.13 s · 75 frames/);
  assert.equal(editor.framesInput.value, '75');

  // Cancelling preflight restores non-destructive trim intact
  await editor.queueBatchTarget({ count: 1, boxIndex: 0 });
  assert.equal(queuedTimelines.length, 0);
  assert.equal(editor.state.boxes[0].frames, 150);
  assert.equal(editor.state.boxes[0].trim_out, 75);

  // Confirming preflight commits visible 75 frames for left half and clears trim_out
  cancelPreflight = false;
  await editor.queueBatchTarget({ count: 1, boxIndex: 0 });
  assert.equal(queuedTimelines.length, 1);
  assert.equal(queuedTimelines[0].boxes[0].frames, 75);
  assert.equal(queuedTimelines[0].boxes[0].exact, true);
  assert.equal(queuedTimelines[0].boxes[0].trim_out, undefined);

  // Confirming preflight on split right half commits 75 frames and clears trim_in & source_take so new render plays
  editor.select(1);
  assert.match(editor.titleEl.textContent, /3\.13 s · 75 frames/);
  await editor.queueBatchTarget({ count: 1, boxIndex: 1 });
  assert.equal(queuedTimelines.length, 2);
  assert.equal(queuedTimelines[1].boxes[1].frames, 75);
  assert.equal(queuedTimelines[1].boxes[1].trim_in, undefined);
  assert.equal(queuedTimelines[1].boxes[1].source_take, undefined);
  assert.equal(queuedTimelines[1].boxes[1].source_box, undefined);
  assert.equal(model.visibleFrames(editor.state, 1), 75);
});

test('Transport Loop toggles native video.loop without a range, updates tooltip, and pauses native loop during playRegion', async () => {
  const doc = {
    version: 1,
    boxes: [
      { id: 'a', frames: 73, exact: true, cut: true, prompt: 'Start.', seed: 1 },
      { id: 'b', frames: 48, exact: true, cut: true, prompt: 'End.', seed: 2 },
    ],
  };
  const { studio, editor } = await makeStudioHarness(doc, {
    status: {
      ok: true,
      message: 'done',
      full_video: { filename: 'full.mp4', subfolder: '', type: 'output' },
      full_video_clock: [[0, 121, 0, 1]],
      boxes: [
        { id: 'a', status: 'done', video: { file: { filename: 'a.mp4', subfolder: '', type: 'output' }, frames: 73, fps: 24 } },
        { id: 'b', status: 'done', video: { file: { filename: 'b.mp4', subfolder: '', type: 'output' }, frames: 48, fps: 24 } },
      ],
    },
  });
  try {
    editor.fullLink.setAttribute('href', '/view?filename=full.mp4');
    studio.setView('full');
    const video = studio.activeVideo();
    assert.ok(video);
    assert.equal(video.loop, false);
    assert.equal(studio.transport.loopButton.title, 'Loop playback');

    // Clicking Loop without an In/Out range toggles native video.loop = true.
    studio.transport.loopButton.click();
    assert.equal(video.loop, true);
    assert.equal(studio.transport.loopButton.getAttribute('aria-pressed'), 'true');
    assert.equal(studio.transport.loopButton.title, 'Loop playback (on)');

    // playRegion forces video.loop = false during region playback and restores it on cleanup.
    studio.playRegion({ start: 0.5, end: 1.5, view: 'full', loop: false });
    assert.equal(video.loop, false, 'playRegion suppresses native HTML5 video.loop');
    studio._clearRegionPlayback();
    assert.equal(video.loop, true, 'cleanup restores native video.loop');

    // Marking a range switches loop tooltip to Loop marked range.
    editor.setRange(10, 40);
    studio.syncTransport();
    assert.match(studio.transport.loopButton.title, /Loop marked range/);

    // Clearing range and toggling Loop OFF restores video.loop = false.
    editor.clearRange();
    studio.toggleLoop(false);
    assert.equal(video.loop, false);
    assert.equal(studio.transport.loopButton.title, 'Loop playback');

    // Enabling Loop to start via TimelineEditor dispatches h3c-loop-mode-changed and auto-enables video.loop.
    editor.select(1);
    editor.setLoopToStart(true);
    assert.equal(studio.activeVideo().loop, true, 'h3c-loop-mode-changed auto-enables native video.loop in full view');
    assert.equal(studio.transport.loopButton.getAttribute('aria-pressed'), 'true');
  } finally {
    studio.giveBack();
    editor.destroy();
  }
});

test('Studio.showVideo defers resumeAt seeks until loadedmetadata when readyState === 0, clamps duration, and guards unmounted video', async () => {
  const doc = {
    version: 1,
    boxes: [
      { id: 'a', frames: 160, exact: true, cut: true, prompt: 'Start.', seed: 1 },
    ],
  };
  const { studio, editor } = await makeStudioHarness(doc, {
    status: {
      ok: true,
      message: 'done',
      boxes: [
        { id: 'a', status: 'done', video: { file: { filename: 'a_v1.mp4', subfolder: '', type: 'output' }, frames: 160, fps: 24 } },
      ],
    },
  });
  const origCreate = document.createElement;
  let nextReadyState = 0;
  let nextDuration = 6.58;
  document.createElement = (tag) => {
    const node = origCreate(tag);
    if (String(tag).toLowerCase() === 'video') {
      node.readyState = nextReadyState;
      node.duration = nextDuration;
      node.playCalls = 0;
      node.play = () => { node.playCalls += 1; node.paused = false; return Promise.resolve(); };
    }
    return node;
  };
  try {
    // 1) Deferred seek + play when readyState === 0
    studio.resumeAt = { time: 4.25, playing: true };
    studio.showVideo('/view?filename=a_v2.mp4', { view: 'take', box: 'a' });
    const v1 = studio.activeVideo();
    assert.equal(v1.tagName, 'VIDEO');
    assert.equal(v1.currentTime, 0, 'must not assign currentTime before loadedmetadata when readyState === 0');
    assert.equal(v1.playCalls, 0, 'must not call play() before loadedmetadata when readyState === 0');
    assert.notEqual(v1.autoplay, true, 'must not set autoplay before loadedmetadata when readyState === 0');

    v1.readyState = 1;
    v1.dispatchEvent({ type: 'loadedmetadata' });
    assert.equal(v1.currentTime, 4.25, 'loadedmetadata applies exact resume timestamp');
    assert.equal(v1.playCalls, 1, 'loadedmetadata calls play() when resume.playing is true');
    assert.equal(editor.playheadFrame, Math.round(4.25 * 24), 'loadedmetadata syncs playhead to resumed frame');

    // 2) Clamps resume.time to video.duration when target take is shorter and stays paused when resume.playing is false
    nextDuration = 2.5;
    studio.resumeAt = { time: 5.0, playing: false };
    studio.showVideo('/view?filename=a_short.mp4', { view: 'take', box: 'a' });
    const vShort = studio.activeVideo();
    assert.equal(vShort.currentTime, 0);
    vShort.readyState = 1;
    vShort.dispatchEvent({ type: 'loadedmetadata' });
    assert.equal(vShort.currentTime, 2.5, 'resume timestamp clamps to shorter take duration');
    assert.equal(vShort.playCalls, 0, 'paused resume does not call play()');

    // 3) Unmounted video ignores stale loadedmetadata callback
    nextDuration = 6.58;
    studio.resumeAt = { time: 3.0, playing: true };
    studio.showVideo('/view?filename=a_stale.mp4', { view: 'take', box: 'a' });
    const staleVideo = studio.activeVideo();
    studio.showVideo('/view?filename=a_fresh.mp4', { view: 'take', box: 'a' });
    const freshVideo = studio.activeVideo();
    assert.notEqual(staleVideo, freshVideo);
    staleVideo.readyState = 1;
    staleVideo.dispatchEvent({ type: 'loadedmetadata' });
    assert.equal(staleVideo.currentTime, 0, 'unmounted video must not seek on stale loadedmetadata');
    assert.equal(staleVideo.playCalls, 0, 'unmounted video must not play on stale loadedmetadata');
  } finally {
    document.createElement = origCreate;
    studio.giveBack();
    editor.destroy();
  }
});

test('Studio.refreshPlayer holds live preview across execution_success until render status resolves, and clears on error/view switch', async () => {
  const { idleWatch } = await import('../../web/h3c_render_watch.mjs');
  const doc = {
    version: 1,
    boxes: [
      { id: 'a', frames: 73, exact: true, cut: true, prompt: 'First.', seed: 1 },
      { id: 'b', frames: 73, exact: true, cut: true, prompt: 'Second.', seed: 2 },
    ],
  };
  const { studio, editor } = await makeStudioHarness(doc, {
    status: {
      ok: true,
      message: 'done',
      boxes: [
        { id: 'a', status: 'outdated', reason: 'Prompt changed', video: { file: { filename: 'a_old.mp4', subfolder: '', type: 'output' }, frames: 73, fps: 24 } },
        { id: 'b', status: 'done', video: { file: { filename: 'b_done.mp4', subfolder: '', type: 'output' }, frames: 73, fps: 24 } },
      ],
    },
  });
  try {
    studio.view = 'take';
    studio.host.runningBox = () => 1;
    studio.host.runningBridge = () => null;

    // 1) Render in progress mounts .h3cx-live preview
    const liveWatch = {
      ...idleWatch(),
      running: true,
      step: 10,
      total: 10,
      preview: { source: 'kj', mime: 'image/jpeg', data: 'AAAA', step: 10, total: 10, msPerStep: null },
    };
    studio.refreshPlayer(liveWatch);
    const liveEl = studio.screen.firstElementChild;
    assert.ok(liveEl?.classList?.contains?.('h3cx-live'), 'live preview element is mounted while rendering');

    // 2) execution_success clears watch.running/preview while pendingRenderStatus is set for box 1:
    //    refreshPlayer must hold .h3cx-live instead of flashing stale pre-render a_old.mp4
    studio.host.runningBox = () => null;
    studio.host.pendingRenderStatus = { box: 1, bridge: null };
    studio.refreshPlayer(idleWatch());
    assert.equal(studio.screen.firstElementChild, liveEl, 'live preview must stay mounted while render status is pending');

    // 3) Status arrives and clears pendingRenderStatus: refreshPlayer tears down live preview and mounts new video
    studio.host.pendingRenderStatus = null;
    editor.setStatus({
      ok: true,
      message: 'done',
      boxes: [
        { id: 'a', status: 'done', video: { file: { filename: 'a_new.mp4', subfolder: '', type: 'output' }, frames: 73, fps: 24 } },
        { id: 'b', status: 'done', video: { file: { filename: 'b_done.mp4', subfolder: '', type: 'output' }, frames: 73, fps: 24 } },
      ],
    });
    studio.refreshPlayer(idleWatch());
    assert.equal(studio.activeVideo().tagName, 'VIDEO');
    assert.equal(studio.activeVideo().src, '/view?filename=a_new.mp4');

    // 4) Switching to another clip or calling setView() clears pendingRenderStatus so live preview never sticks
    studio.host.runningBox = () => 1;
    studio.refreshPlayer(liveWatch);
    assert.ok(studio.screen.firstElementChild?.classList?.contains?.('h3cx-live'));
    studio.host.runningBox = () => null;
    studio.host.pendingRenderStatus = { box: 1, bridge: null };
    studio.setView('full');
    assert.equal(studio.host.pendingRenderStatus, null, 'setView must clear pendingRenderStatus');

    // 5) execution_error / execution_interrupted must NOT hold live preview
    studio.view = 'take';
    studio.host.runningBox = () => 1;
    studio.refreshPlayer(liveWatch);
    studio.host.runningBox = () => null;
    studio.host.pendingRenderStatus = { box: 1, bridge: null };
    studio.refreshPlayer({ ...idleWatch(), failure: { node: '1', type: 'KSampler', message: 'OOM' } });
    assert.equal(studio.screen.firstElementChild?.classList?.contains?.('h3cx-live'), false, 'failure tears down live preview');

    // 6) Structural check: web/h3c_timeline.js sets pendingRenderStatus on owned execution_success,
    // forces a fresh post-render status poll on RUN_ENDS, and clears pendingRenderStatus in refresh()
    const timelineJs = readWeb('h3c_timeline.js');
    assert.match(timelineJs, /host\.pendingRenderStatus\s*=\s*\{\s*box:\s*finishedBox,\s*bridge:\s*finishedBridge\s*\}/);
    assert.match(timelineJs, /host\.recoverImageResult\(endedPromptId\);\s*\n\s*host\.schedule\(0,\s*\{\s*force:\s*true\s*\}\)/);
    assert.match(timelineJs, /if\s*\(this\.pendingRenderStatus\s*&&\s*!this\.timer\)/);
    assert.match(timelineJs, /this\.pendingRenderStatus\s*=\s*null/);
  } finally {
    studio.giveBack();
    editor.destroy();
  }
});

test('STUDIO_SHORTCUTS registry and modal: ? opens/toggles, Esc dismisses, restores focus, suppresses in inputs/modals, and stays reachable in mobileMore', async () => {
  const doc = {
    version: 1,
    boxes: [
      { id: 'a', frames: 90, exact: true, cut: true, prompt: 'First.', seed: 1 },
    ],
  };
  const { studio, editor } = await makeStudioHarness(doc);
  const { STUDIO_SHORTCUTS } = await import('../../web/h3c_studio.mjs');

  try {
    // 1) Registry structure & required entries (17-frame stepping and lift delete)
    assert.ok(Array.isArray(STUDIO_SHORTCUTS) && STUDIO_SHORTCUTS.length === 5);
    assert.deepEqual(
      STUDIO_SHORTCUTS.map((group) => group.category),
      [
        'Playback and Shuttle',
        'Navigation and 17-Frame Stepping',
        'Editing and Marking',
        'History and Workspace',
        'Help',
      ],
    );
    const allItems = STUDIO_SHORTCUTS.flatMap((g) => g.items);
    assert.ok(
      allItems.some((item) => item.keys.includes('Shift') && item.keys.includes('←') && /17/.test(item.description)),
      'registry includes Shift+Left 17-frame jump',
    );
    assert.ok(
      allItems.some((item) => item.keys.includes('Shift') && item.keys.includes('→') && /17/.test(item.description)),
      'registry includes Shift+Right 17-frame jump',
    );
    assert.ok(
      allItems.some((item) => item.keys.includes('Shift') && item.keys.includes('Delete') && /lift delete/i.test(item.description)),
      'registry includes Shift+Delete lift delete',
    );

    // 2) Dialog DOM renders pinned header, scrollable body, categories, combos, and <kbd> badges from STUDIO_SHORTCUTS
    assert.ok(studio.shortcutsDialog, 'Studio builds shortcutsDialog');
    assert.equal(studio.shortcutsDialog.tagName, 'DIALOG');
    assert.equal(studio.shortcutsDialog.classList.contains('h3cx-shortcuts'), true);
    const { getFocusableElements } = await import('../../web/h3c_focus_trap.mjs');
    const shortcutsHeader = findAll(studio.shortcutsDialog, (n) => n.classList?.contains?.('h3cx-shortcuts-header'));
    const shortcutsBody = findAll(studio.shortcutsDialog, (n) => n.classList?.contains?.('h3cx-shortcuts-body'));
    const shortcutsCombos = findAll(studio.shortcutsDialog, (n) => n.classList?.contains?.('h3cx-shortcuts-combo'));
    assert.equal(shortcutsHeader.length, 1, 'shortcutsDialog renders a single .h3cx-shortcuts-header');
    assert.equal(shortcutsBody.length, 1, 'shortcutsDialog renders a single .h3cx-shortcuts-body');
    assert.equal(shortcutsBody[0].getAttribute('tabindex'), '0', '.h3cx-shortcuts-body is keyboard-focusable');
    assert.equal(shortcutsBody[0].getAttribute('role'), 'region', '.h3cx-shortcuts-body has landmark region role');
    assert.equal(shortcutsBody[0].getAttribute('aria-label'), 'Keyboard shortcuts list', '.h3cx-shortcuts-body has accessible label');
    assert.equal(
      getFocusableElements(studio.shortcutsDialog).includes(shortcutsBody[0]),
      true,
      'focus trap includes .h3cx-shortcuts-body in Tab cycle',
    );
    assert.equal(shortcutsHeader[0].contains(studio._shortcutsCloseBtn), true, 'Close button lives in pinned header');
    assert.equal(shortcutsHeader[0].contains(studio._shortcutsModeGroup), true, 'Mode radiogroup lives in pinned header');
    assert.equal(shortcutsHeader[0].contains(studio._shortcutsNote), true, 'Shortcut note lives in pinned header');
    assert.equal(shortcutsBody[0].contains(studio._shortcutsGrid), true, 'Shortcuts grid lives in scrollable body');
    assert.ok(shortcutsCombos.length >= 20, 'Every shortcut key sequence renders inside .h3cx-shortcuts-combo');
    const headings = findAll(studio.shortcutsDialog, (n) => n.tagName === 'H3').map((n) => n.textContent);
    assert.deepEqual(headings, ['Playback & Shuttle', 'Seam & Continuity', 'Editing & Patches', 'Project & View']);
    const kbds = findAll(studio.shortcutsDialog, (n) => n.tagName === 'KBD').map((n) => n.textContent);
    assert.ok(kbds.includes('Space') && kbds.includes('Shift') && kbds.includes('Delete') && kbds.includes('?'));
    assert.match(studio.shortcutsDialog.textContent, /17 frames/);
    assert.match(studio.shortcutsDialog.textContent, /Lift delete/i);

    // 3) Header button is in projectActions with accessible label and icon
    assert.equal(studio.shortcutsButton.parentNode, studio.projectActions);
    assert.equal(studio.shortcutsButton.getAttribute('aria-label'), 'Keyboard shortcuts (?)');
    assert.equal(studio.shortcutsButton.getAttribute('aria-haspopup'), 'dialog');

    // 4) '?' opens modal, traps/moves focus inside, and '?' toggles it closed with focus restored
    studio.shortcutsButton.focus();
    assert.equal(document.activeElement, studio.shortcutsButton);

    const openEv = makeKeyEvent('?', studio.root, { shiftKey: true });
    studio.key(openEv);
    assert.equal(openEv.defaultPrevented, true);
    assert.equal(studio.shortcutsDialog.open, true);
    assert.equal(studio.shortcutsDialog.getAttribute('aria-modal'), 'true');
    assert.equal(studio.shortcutsDialog.contains(document.activeElement), true, 'focus moves inside shortcuts dialog');

    // Non-close shortcuts are blocked while shortcutsDialog is open
    const blockedSpace = makeKeyEvent(' ', studio.shortcutsDialog);
    studio.key(blockedSpace);
    assert.equal(blockedSpace.stopped, true);
    assert.equal(blockedSpace.defaultPrevented, false);
    assert.equal(studio.shortcutsDialog.open, true);

    // '?' toggles modal closed and restores focus to opener
    const toggleCloseEv = makeKeyEvent('?', studio.shortcutsDialog, { shiftKey: true });
    studio.key(toggleCloseEv);
    assert.equal(toggleCloseEv.defaultPrevented, true);
    assert.equal(studio.shortcutsDialog.open, false);
    assert.equal(document.activeElement, studio.shortcutsButton, 'focus restores to previous opener after ? toggle');

    // 5) Escape dismisses shortcutsDialog without closing Studio, and restores focus
    studio.historyButton.focus();
    studio.key(makeKeyEvent('?', studio.root));
    assert.equal(studio.shortcutsDialog.open, true);
    assert.equal(studio.shortcutsDialog.contains(document.activeElement), true);

    const escEv = makeKeyEvent('Escape', studio.shortcutsDialog);
    studio.key(escEv);
    assert.equal(escEv.defaultPrevented, true);
    assert.equal(studio.shortcutsDialog.open, false);
    assert.equal(studio.root.hidden, false, 'Escape closes shortcuts dialog without closing Studio');
    assert.equal(document.activeElement, studio.historyButton, 'focus restores to previously focused control on Escape');

    // 6) Suppression inside editable inputs (input, textarea, select, contenteditable)
    const editableNodes = [
      Object.assign(document.createElement('input'), { type: 'text' }),
      document.createElement('textarea'),
      document.createElement('select'),
      (() => { const d = document.createElement('div'); d.setAttribute('contenteditable', 'true'); d.isContentEditable = true; return d; })(),
    ];
    for (const node of editableNodes) {
      document.activeElement = node;
      const ev = makeKeyEvent('?', node, { shiftKey: true });
      studio.key(ev);
      assert.equal(ev.defaultPrevented, false, `? must not preventDefault inside ${node.tagName}`);
      assert.equal(studio.shortcutsDialog.open, false, `? must not open shortcuts dialog inside ${node.tagName}`);
    }
    document.activeElement = studio.root;

    // 7) Suppression with Ctrl/Meta/Alt modifiers
    for (const mod of [{ ctrlKey: true }, { metaKey: true }, { altKey: true }]) {
      const ev = makeKeyEvent('?', studio.root, mod);
      studio.key(ev);
      assert.equal(ev.defaultPrevented, false);
      assert.equal(studio.shortcutsDialog.open, false);
    }

    // 8) Suppression when other modals are open
    studio.historyDialog.open = true;
    studio.key(makeKeyEvent('?', studio.root, { shiftKey: true }));
    assert.equal(studio.shortcutsDialog.open, false, 'blocked when historyDialog is open');
    studio.historyDialog.open = false;

    studio.exportDialog = { open: true };
    studio.key(makeKeyEvent('?', studio.root, { shiftKey: true }));
    assert.equal(studio.shortcutsDialog.open, false, 'blocked when exportDialog is open');
    studio.exportDialog = null;

    studio.datasetExportDialog = { isOpen: true, close() {} };
    studio.key(makeKeyEvent('?', studio.root, { shiftKey: true }));
    assert.equal(studio.shortcutsDialog.open, false, 'blocked when datasetExportDialog is open');
    studio.datasetExportDialog = null;

    studio.libraryManager = { isOpen: true, close() {} };
    studio.key(makeKeyEvent('?', studio.root, { shiftKey: true }));
    assert.equal(studio.shortcutsDialog.open, false, 'blocked when libraryManager is open');
    studio.libraryManager = null;

    // 9) Narrow viewport moves projectActions (including shortcutsButton) into mobileMore
    studio.mobileMedia = { matches: true, addEventListener() {}, removeEventListener() {} };
    studio.renderMobile();
    assert.equal(studio.projectActions.parentNode, studio.mobileMore);
    assert.equal(studio.mobileMore.contains(studio.shortcutsButton), true);
    assert.equal(studio.shortcutsButton.getAttribute('aria-label'), 'Keyboard shortcuts (?)');

    // 10) Studio.close() closes an open shortcutsDialog
    studio.historyDialog.close ??= () => { studio.historyDialog.open = false; };
    studio.openShortcutsDialog();
    assert.equal(studio.shortcutsDialog.open, true);
    studio.close();
    assert.equal(studio.shortcutsDialog.open, false);
  } finally {
    studio.giveBack();
    editor.destroy();
  }
});

test('StageTransport playback speed selector (0.25x..4x) emits h3c-transport-rate, syncs snapshot/disabled state, persists across pause/ended/mount, and J/L shuttle reaches 4x/-4x', async () => {
  const doc = {
    version: 1,
    boxes: [{ id: 'a', frames: 124, cut: true, prompt: 'Clip.', seed: 1 }],
  };
  const { studio, editor } = await makeStudioHarness(doc, {
    status: {
      ok: true,
      message: 'done',
      full_video: { file: { filename: 'full.mp4' } },
      full_video_clock: [[0, 124, 0, 1]],
      boxes: [{ id: 'a', status: 'done', video: { file: { filename: 'a.mp4', v: 'T1' }, frames: 124, fps: 24 } }],
    },
  });

  try {
    const tr = studio.transport;
    assert.ok(tr.rateSelect, 'StageTransport must expose rateSelect');
    assert.equal(tr.rateSelect.tagName, 'SELECT');
    assert.deepEqual(
      tr.rateSelect.children.map((opt) => opt.textContent),
      ['0.25x', '0.5x', '0.75x', '1x', '1.5x', '2x', '4x'],
    );
    assert.equal(tr.rateSelect.value, '1');
    assert.equal(tr.snapshot().playbackRate, 1);

    // Disables speed selector when hasVideo is false
    tr.update({ hasVideo: false, playbackRate: 1.5 });
    assert.equal(tr.rateSelect.disabled, true);
    assert.equal(tr.rateSelect.value, '1.5');
    assert.equal(tr.snapshot().playbackRate, 1.5);
    tr.update({ hasVideo: true, playbackRate: 1 });
    assert.equal(tr.rateSelect.disabled, false);

    // Selecting 0.5x emits h3c-transport-rate and updates Studio + active video
    const emittedRates = [];
    tr.root.addEventListener('h3c-transport-rate', (e) => emittedRates.push(e.detail.rate));

    const video = studio.activeVideo();
    assert.ok(video, 'harness must mount active video');
    video.currentTime = 2.0;
    video.duration = 5.0;
    video.paused = true;

    tr.rateSelect.value = '0.5';
    tr.rateSelect.dispatchEvent({ type: 'change' });
    assert.deepEqual(emittedRates, [0.5]);
    assert.equal(studio.playbackRate, 0.5);
    assert.equal(video.playbackRate, 0.5);
    assert.equal(tr.snapshot().playbackRate, 0.5);

    // Out-of-range and invalid rates clamp to [0.25, 4] (or 1 for invalid)
    assert.equal(studio.setPlaybackRate(0.1), 0.25);
    assert.equal(video.playbackRate, 0.25);
    assert.equal(studio.setPlaybackRate(9), 4);
    assert.equal(video.playbackRate, 4);
    assert.equal(studio.setPlaybackRate('invalid'), 1);
    assert.equal(video.playbackRate, 1);

    // Choose 1.5x base rate and verify persistence across Space play/pause, stepFrames, and ended
    studio.setPlaybackRate(1.5);
    assert.equal(video.playbackRate, 1.5);
    assert.equal(tr.rateSelect.value, '1.5');

    studio.togglePlayback(); // play
    assert.equal(video.paused, false);
    assert.equal(video.playbackRate, 1.5);

    studio.togglePlayback(); // pause
    assert.equal(video.paused, true);
    assert.equal(video.playbackRate, 1.5);

    studio.stepFrames(1);
    assert.equal(video.playbackRate, 1.5);

    video.dispatchEvent({ type: 'ended' });
    assert.equal(studio.shuttleSpeed, 0);
    assert.equal(video.playbackRate, 1.5, 'ended must restore chosen playbackRate instead of resetting to 1');

    // Newly mounted <video> and SequencePlayer inherit chosen playbackRate
    studio.showVideo('/view?filename=other.mp4', { view: 'take', box: 'a' });
    const nextVideo = studio.activeVideo();
    assert.notEqual(nextVideo, video);
    assert.equal(nextVideo.playbackRate, 1.5, 'newly mounted <video> must inherit studio.playbackRate');

    const seqPlayer = studio.showSequence({
      duration: 5.0,
      segments: [{ kind: 'video', url: '/view?filename=a.mp4', sourceStartSec: 0, outputStartSec: 0, outputEndSec: 5.0 }],
    });
    assert.equal(seqPlayer.playbackRate, 1.5, 'newly mounted SequencePlayer must inherit studio.playbackRate');

    // Switch back to video for J/K/L 1x -> 2x -> 4x shuttle checks
    studio.showVideo('/view?filename=full.mp4', { view: 'full' });
    const shuttleVideo = studio.activeVideo();
    shuttleVideo.currentTime = 3.0;
    shuttleVideo.duration = 5.0;
    shuttleVideo.paused = true;

    // L: 1x -> 2x -> 4x (clamps at 4x)
    studio.key(makeKeyEvent('l', studio.root));
    assert.equal(studio.shuttleSpeed, 1);
    assert.equal(shuttleVideo.playbackRate, 1);
    studio.key(makeKeyEvent('l', studio.root));
    assert.equal(studio.shuttleSpeed, 2);
    assert.equal(shuttleVideo.playbackRate, 2);
    studio.key(makeKeyEvent('l', studio.root));
    assert.equal(studio.shuttleSpeed, 4);
    assert.equal(shuttleVideo.playbackRate, 4);
    assert.equal(tr.fwdSpeedEl.textContent, '4×');
    studio.key(makeKeyEvent('l', studio.root));
    assert.equal(studio.shuttleSpeed, 4, 'L shuttle clamps at 4x');

    // K restores chosen base playbackRate (1.5x), not 4x or 1x
    studio.key(makeKeyEvent('k', studio.root));
    assert.equal(shuttleVideo.paused, true);
    assert.equal(studio.shuttleSpeed, 0);
    assert.equal(shuttleVideo.playbackRate, 1.5);

    // Space after 4x L shuttle pauses and restores base playbackRate (1.5x)
    studio.key(makeKeyEvent('l', studio.root));
    studio.key(makeKeyEvent('l', studio.root));
    studio.key(makeKeyEvent('l', studio.root));
    assert.equal(shuttleVideo.playbackRate, 4);
    studio.key(makeKeyEvent(' ', studio.root));
    assert.equal(shuttleVideo.paused, true);
    assert.equal(studio.shuttleSpeed, 0);
    assert.equal(shuttleVideo.playbackRate, 1.5);

    // J: -1x -> -2x -> -4x (clamps at -4x), K stops and preserves base playbackRate
    studio.key(makeKeyEvent('j', studio.root));
    assert.equal(studio.shuttleSpeed, -1);
    studio.key(makeKeyEvent('j', studio.root));
    assert.equal(studio.shuttleSpeed, -2);
    studio.key(makeKeyEvent('j', studio.root));
    assert.equal(studio.shuttleSpeed, -4);
    assert.equal(tr.revSpeedEl.textContent, '4×');
    studio.key(makeKeyEvent('j', studio.root));
    assert.equal(studio.shuttleSpeed, -4, 'J shuttle clamps at -4x');
    studio.key(makeKeyEvent('k', studio.root));
    assert.equal(studio.shuttleSpeed, 0);
    assert.equal(shuttleVideo.playbackRate, 1.5);
  } finally {
    studio.giveBack();
    editor.destroy();
  }
});

test('h3c_shortcuts shared module: persistence, character matcher (incl. macOS event.code & non-QWERTY guard), playback scrubbers, and shouldNativeSpacePassThrough', async () => {
  const {
    SHORTCUTS_PREFS_KEY,
    SHORTCUT_MODE_OPTIONS,
    STUDIO_SHORTCUTS,
    loadShortcutPrefs,
    saveShortcutPrefs,
    matchesCharacterShortcut,
    matchesAltShortcut,
    isPlaybackScrubber,
    shouldNativeSpacePassThrough,
    formatShortcutItemKeys,
    formatShortcutHint,
    formatLabelWithShortcut,
    shortcutsDialogNote,
  } = await import('../../web/h3c_shortcuts.mjs');

  // 1) Persistence under h3cx-shortcuts-prefs with safe fallback on malformed/missing/throwing storage
  const map = new Map();
  const fakeStorage = {
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => map.set(k, String(v)),
  };
  assert.deepEqual(loadShortcutPrefs(fakeStorage), { version: 2, mode: 'single', presetId: 'h3-default', overrides: {} });
  // Legacy v1 { mode } payload migrates cleanly to v2
  map.set(SHORTCUTS_PREFS_KEY, JSON.stringify({ mode: 'modifier' }));
  assert.deepEqual(loadShortcutPrefs(fakeStorage), { version: 2, mode: 'modifier', presetId: 'h3-default', overrides: {} });
  saveShortcutPrefs({ mode: 'modifier' }, fakeStorage);
  assert.equal(map.get(SHORTCUTS_PREFS_KEY), JSON.stringify({ version: 2, mode: 'modifier', presetId: 'h3-default', overrides: {} }));
  assert.deepEqual(loadShortcutPrefs(fakeStorage), { version: 2, mode: 'modifier', presetId: 'h3-default', overrides: {} });
  map.set(SHORTCUTS_PREFS_KEY, '{broken-json');
  assert.deepEqual(loadShortcutPrefs(fakeStorage), { version: 2, mode: 'single', presetId: 'h3-default', overrides: {} });
  map.set(SHORTCUTS_PREFS_KEY, JSON.stringify({ mode: 'unknown-mode' }));
  assert.deepEqual(loadShortcutPrefs(fakeStorage), { version: 2, mode: 'single', presetId: 'h3-default', overrides: {} });
  const throwingStorage = {
    getItem() { throw new Error('denied'); },
    setItem() { throw new Error('denied'); },
  };
  assert.deepEqual(loadShortcutPrefs(throwingStorage), { version: 2, mode: 'single', presetId: 'h3-default', overrides: {} });
  assert.deepEqual(saveShortcutPrefs({ mode: 'off' }, throwingStorage), { version: 2, mode: 'off', presetId: 'h3-default', overrides: {} });

  // Throwing globalThis.localStorage getter (strict privacy mode / sandboxed iframe SecurityError)
  const origLocalStorageDesc = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  try {
    Object.defineProperty(globalThis, 'localStorage', {
      configurable: true,
      get() {
        const err = new Error('Access is denied for this document.');
        err.name = 'SecurityError';
        throw err;
      },
    });
    assert.deepEqual(loadShortcutPrefs(), { version: 2, mode: 'single', presetId: 'h3-default', overrides: {} }, 'loadShortcutPrefs() must not throw when localStorage getter throws SecurityError');
    assert.deepEqual(saveShortcutPrefs({ mode: 'off' }), { version: 2, mode: 'off', presetId: 'h3-default', overrides: {} }, 'saveShortcutPrefs() must not throw when localStorage getter throws SecurityError');
  } finally {
    if (origLocalStorageDesc) Object.defineProperty(globalThis, 'localStorage', origLocalStorageDesc);
    else delete globalThis.localStorage;
  }

  // 2) matchesCharacterShortcut across single, modifier (macOS event.code + non-QWERTY safety), and off
  assert.equal(matchesCharacterShortcut({ key: 's', code: 'KeyS' }, 'split', 'single'), true);
  assert.equal(matchesCharacterShortcut({ key: 's', code: 'KeyS', altKey: true, shiftKey: true }, 'split', 'single'), false);
  assert.equal(matchesCharacterShortcut({ key: 's', code: 'KeyS' }, 'split', 'modifier'), false);
  assert.equal(matchesCharacterShortcut({ key: 'S', code: 'KeyS', altKey: true, shiftKey: true }, 'split', 'modifier'), true);
  // macOS Option+Shift+S emits composed symbol 'Í' in event.key, matched via event.code === 'KeyS'
  assert.equal(matchesCharacterShortcut({ key: 'Í', code: 'KeyS', altKey: true, shiftKey: true }, 'split', 'modifier'), true);
  // macOS Option+Shift+/ emits '¿' in event.key, matched via event.code === 'Slash'
  assert.equal(matchesCharacterShortcut({ key: '¿', code: 'Slash', altKey: true, shiftKey: true }, 'help', 'modifier'), true);
  // Dead key still uses event.code fallback
  assert.equal(matchesCharacterShortcut({ key: 'Dead', code: 'KeyI', altKey: true, shiftKey: true }, 'markIn', 'modifier'), true);
  // Non-QWERTY layouts (Dvorak/Colemak/AZERTY): ASCII event.key must NOT fall back to physical event.code
  assert.equal(
    matchesCharacterShortcut({ key: 'R', code: 'KeyO', altKey: true, shiftKey: true }, 'markOut', 'modifier'),
    false,
    'Dvorak Alt+Shift+R (code KeyO) must not misfire markOut',
  );
  assert.equal(
    matchesCharacterShortcut({ key: 'R', code: 'KeyS', altKey: true, shiftKey: true }, 'split', 'modifier'),
    false,
    'Colemak Alt+Shift+R (code KeyS) must not misfire split',
  );
  assert.equal(
    matchesCharacterShortcut({ key: 'O', code: 'KeyS', altKey: true, shiftKey: true }, 'markOut', 'modifier'),
    true,
    'Dvorak Alt+Shift+O (code KeyS) matches markOut by event.key',
  );
  assert.equal(
    matchesCharacterShortcut({ key: 'O', code: 'KeyS', altKey: true, shiftKey: true }, 'split', 'modifier'),
    false,
    'Dvorak Alt+Shift+O (code KeyS) must not misfire split',
  );
  assert.equal(matchesCharacterShortcut({ key: '?', code: 'Slash', shiftKey: true }, 'help', 'modifier'), false);
  assert.equal(matchesCharacterShortcut({ key: '?', code: 'Slash', shiftKey: true }, 'help', 'off'), false);
  assert.equal(matchesCharacterShortcut({ key: 's', code: 'KeyS', altKey: true, shiftKey: true }, 'split', 'off'), false);
  assert.equal(matchesCharacterShortcut({ key: 's', code: 'KeyS', repeat: true }, 'split', 'single'), false);
  // Tightened printable ASCII punctuation guard: '-', '_', '!', ';' on QWERTZ/AZERTY must not fall back to event.code
  for (const ch of ['-', '_', '!', ';']) {
    assert.equal(
      matchesCharacterShortcut({ key: ch, code: 'Slash', altKey: true, shiftKey: true }, 'help', 'modifier'),
      false,
      `printable ASCII '${ch}' (code Slash) must not misfire help in modifier mode`,
    );
    assert.equal(
      matchesCharacterShortcut({ key: ch, code: 'KeyS', altKey: true, shiftKey: true }, 'split', 'modifier'),
      false,
      `printable ASCII '${ch}' (code KeyS) must not misfire split in modifier mode`,
    );
  }
  // WCAG 2.1.4 prevMarker: Shift+M in 'single', remapped to Alt+Shift+P in 'modifier' (no collision with Alt+Shift+M), disabled in 'off', and never misfires on AZERTY '?'
  assert.equal(matchesCharacterShortcut({ key: 'M', code: 'KeyM', shiftKey: true }, 'prevMarker', 'single'), true);
  assert.equal(matchesCharacterShortcut({ key: 'm', code: 'KeyM', shiftKey: false }, 'prevMarker', 'single'), false);
  assert.equal(matchesCharacterShortcut({ key: 'm', code: 'KeyM', shiftKey: false }, 'm', 'single'), true, 'lookup by key "m" still resolves marker, not prevMarker');
  assert.equal(matchesCharacterShortcut({ key: 'M', code: 'KeyM', shiftKey: true }, 'prevMarker', 'modifier'), false);
  assert.equal(matchesCharacterShortcut({ key: 'M', code: 'KeyM', altKey: true, shiftKey: true }, 'prevMarker', 'modifier'), false, 'Alt+Shift+M must not collide with prevMarker');
  assert.equal(matchesCharacterShortcut({ key: 'P', code: 'KeyP', altKey: true, shiftKey: true }, 'prevMarker', 'modifier'), true, 'Alt+Shift+P matches prevMarker in modifier mode');
  assert.equal(matchesCharacterShortcut({ key: '∏', code: 'KeyP', altKey: true, shiftKey: true }, 'prevMarker', 'modifier'), true, 'macOS Option+Shift+P matches prevMarker in modifier mode');
  assert.equal(matchesCharacterShortcut({ key: 'L', code: 'KeyP', altKey: true, shiftKey: true }, 'prevMarker', 'modifier'), false, 'non-QWERTY ASCII key on KeyP must not misfire prevMarker');
  assert.equal(matchesCharacterShortcut({ key: 'P', code: 'KeyP', altKey: true, shiftKey: true }, 'prevMarker', 'single'), false, 'Alt+Shift+P does not fire prevMarker in single mode');
  assert.equal(matchesCharacterShortcut({ key: 'P', code: 'KeyP', altKey: true, shiftKey: true }, 'prevMarker', 'off'), false, 'Alt+Shift+P disabled in off mode');
  assert.equal(matchesCharacterShortcut({ key: 'M', code: 'KeyM', shiftKey: true }, 'prevMarker', 'off'), false);
  assert.equal(matchesCharacterShortcut({ key: '?', code: 'KeyM', shiftKey: true }, 'prevMarker', 'single'), false, 'AZERTY Shift+? (code KeyM) must not misfire prevMarker');
  assert.equal(matchesCharacterShortcut({ key: '?', code: 'KeyM', shiftKey: true }, 'prevMarker', 'off'), false, 'AZERTY Shift+? (code KeyM) must not misfire prevMarker in off mode');

  // 2b) matchesAltShortcut shared helper (Alt+X / Alt+M): guards Shift, repeat, Ctrl/Meta, and non-QWERTY printable ASCII
  assert.equal(matchesAltShortcut({ key: 'x', code: 'KeyX', altKey: true }, 'x', 'KeyX'), true);
  assert.equal(matchesAltShortcut({ key: '≈', code: 'KeyX', altKey: true }, 'x', 'KeyX'), true, 'macOS Option+X composed char matches via code');
  assert.equal(matchesAltShortcut({ key: 'Dead', code: 'KeyX', altKey: true }, 'x', 'KeyX'), true, 'Dead key matches via code');
  assert.equal(matchesAltShortcut({ key: 'x', code: 'KeyB', altKey: true }, 'x', 'KeyX'), true, 'Dvorak Alt+X matches by event.key');
  assert.equal(matchesAltShortcut({ key: 'q', code: 'KeyX', altKey: true }, 'x', 'KeyX'), false, 'Dvorak Alt+Q (code KeyX) must not clear range');
  assert.equal(matchesAltShortcut({ key: 'X', code: 'KeyX', altKey: true, shiftKey: true }, 'x', 'KeyX'), false, 'Alt+Shift+X rejected');
  assert.equal(matchesAltShortcut({ key: 'x', code: 'KeyX', altKey: true, repeat: true }, 'x', 'KeyX'), false, 'repeated Alt+X rejected');
  assert.equal(matchesAltShortcut({ key: 'x', code: 'KeyX', altKey: true, ctrlKey: true }, 'x', 'KeyX'), false, 'Ctrl+Alt+X rejected');
  assert.equal(matchesAltShortcut({ key: 'x', code: 'KeyX', altKey: true, metaKey: true }, 'x', 'KeyX'), false, 'Meta+Alt+X rejected');
  assert.equal(matchesAltShortcut({ key: 'µ', code: 'KeyM', altKey: true }, 'm', 'KeyM'), true, 'macOS Option+M matches via code');
  assert.equal(matchesAltShortcut({ key: '?', code: 'KeyM', altKey: true }, 'm', 'KeyM'), false, 'AZERTY printable ASCII on KeyM rejected');

  // 3) formatShortcutItemKeys, formatShortcutHint, and formatLabelWithShortcut adapt character items per mode
  const prevMarkerItem = STUDIO_SHORTCUTS.flatMap((g) => g.items).find((it) => it.action === 'prevMarker');
  assert.ok(prevMarkerItem, 'STUDIO_SHORTCUTS must include prevMarker');
  assert.deepEqual(formatShortcutItemKeys(prevMarkerItem, 'single'), {
    keys: ['Shift', 'M'],
    altKeys: null,
    disabled: false,
  });
  assert.deepEqual(formatShortcutItemKeys(prevMarkerItem, 'modifier'), {
    keys: ['Alt', 'Shift', 'P'],
    altKeys: null,
    disabled: false,
  });
  assert.deepEqual(formatShortcutItemKeys(prevMarkerItem, 'off'), {
    keys: [],
    altKeys: null,
    disabled: true,
  });
  assert.equal(formatShortcutHint('prevMarker', 'single'), 'Shift+M');
  assert.equal(formatShortcutHint('prevMarker', 'modifier'), 'Alt+Shift+P');
  assert.equal(formatShortcutHint('prevMarker', 'off'), '');
  assert.equal(formatLabelWithShortcut('Rewind', 'shuttleBack', 'single'), 'Rewind (J)');
  assert.equal(formatLabelWithShortcut('Rewind', 'shuttleBack', 'modifier'), 'Rewind (Alt+Shift+J)');
  assert.equal(formatLabelWithShortcut('Rewind', 'shuttleBack', 'off'), 'Rewind');
  assert.equal(formatLabelWithShortcut('Add marker', 'marker', 'single'), 'Add marker (M)');
  assert.equal(formatLabelWithShortcut('Add marker', 'marker', 'modifier'), 'Add marker (Alt+Shift+M)');
  assert.equal(formatLabelWithShortcut('Add marker', 'marker', 'off'), 'Add marker');
  assert.deepEqual(formatShortcutItemKeys({ keys: ['S'], characterKey: true }, 'modifier'), {
    keys: ['Alt', 'Shift', 'S'],
    altKeys: null,
    disabled: false,
  });
  assert.deepEqual(formatShortcutItemKeys({ keys: ['S'], characterKey: true }, 'off'), {
    keys: [],
    altKeys: null,
    disabled: true,
  });
  assert.deepEqual(formatShortcutItemKeys({ keys: ['Shift', 'M'], characterKey: true, singleOnly: true }, 'single'), {
    keys: ['Shift', 'M'],
    altKeys: null,
    disabled: false,
  });
  assert.deepEqual(formatShortcutItemKeys({ keys: ['Shift', 'M'], characterKey: true, singleOnly: true }, 'modifier'), {
    keys: [],
    altKeys: null,
    disabled: true,
  });
  assert.deepEqual(formatShortcutItemKeys({ keys: ['Shift', 'M'], characterKey: true, singleOnly: true }, 'off'), {
    keys: [],
    altKeys: null,
    disabled: true,
  });
  assert.deepEqual(formatShortcutItemKeys({ keys: ['Space'] }, 'off'), {
    keys: ['Space'],
    altKeys: null,
    disabled: false,
  });
  const offOption = SHORTCUT_MODE_OPTIONS.find((opt) => opt.id === 'off');
  assert.match(offOption.description, /Alt\+X.*Alt\+M|Alt\+M.*Alt\+X/, 'Off mode option mentions both Alt+X and Alt+M');
  assert.match(shortcutsDialogNote('off'), /Alt\+X.*Alt\+M|Alt\+M.*Alt\+X/, 'Off mode dialog note mentions both Alt+X and Alt+M');

  // 4) shouldNativeSpacePassThrough covers all <button> elements and interactive ARIA roles,
  // while preserving Space-to-play on timeline clip focus targets and playback scrubbers
  const btnOutsideDialog = document.createElement('button');
  assert.equal(shouldNativeSpacePassThrough(btnOutsideDialog), true, 'toolbar <button> passes Space through');
  for (const role of ['button', 'tab', 'menuitem', 'menuitemcheckbox', 'menuitemradio', 'option', 'checkbox', 'radio', 'switch', 'link']) {
    const widget = document.createElement('div');
    widget.setAttribute('role', role);
    assert.equal(shouldNativeSpacePassThrough(widget), true, `role="${role}" passes Space through`);
  }
  const trackClip = document.createElement('div');
  trackClip.className = 'h3ct-track-clip';
  trackClip.setAttribute('role', 'button');
  assert.equal(shouldNativeSpacePassThrough(trackClip), false, 'TrackEditor clip <div> keeps Space-to-play');
  const legacyClip = document.createElement('div');
  legacyClip.className = 'h3ct-box';
  assert.equal(shouldNativeSpacePassThrough(legacyClip), false, 'legacy .h3ct-box <div> keeps Space-to-play');
  const compactSelectBtn = document.createElement('button');
  compactSelectBtn.type = 'button';
  compactSelectBtn.className = 'h3ct-box-select';
  assert.equal(shouldNativeSpacePassThrough(compactSelectBtn), false, 'Compact Timeline .h3ct-box-select <button> keeps Space-to-play');
  const expandedSelectBtn = document.createElement('button');
  expandedSelectBtn.type = 'button';
  expandedSelectBtn.className = 'h3cet-clip-select';
  assert.equal(shouldNativeSpacePassThrough(expandedSelectBtn), false, 'Expanded Timeline .h3cet-clip-select <button> keeps Space-to-play');
  const plainDiv = document.createElement('div');
  assert.equal(shouldNativeSpacePassThrough(plainDiv), false, 'plain container <div> keeps Space-to-play');

  // 5) Targeted playback-scrubber support: ONLY playback scrubbers are exempted, non-scrubber range sliders stay protected
  const seqScrubber = Object.assign(document.createElement('input'), { type: 'range', className: 'h3csp-scrubber' });
  const cmpScrubber = Object.assign(document.createElement('input'), { type: 'range', className: 'h3ccmp-scrubber' });
  const dataScrubber = Object.assign(document.createElement('input'), { type: 'range' });
  dataScrubber.setAttribute('data-playback-scrubber', '');
  const dataScrubberFalse = Object.assign(document.createElement('input'), { type: 'range' });
  dataScrubberFalse.setAttribute('data-playback-scrubber', 'false');
  const dataScrubberDatasetFalse = Object.assign(document.createElement('input'), { type: 'range' });
  dataScrubberDatasetFalse.dataset.playbackScrubber = 'FALSE';
  const splitSlider = Object.assign(document.createElement('input'), { type: 'range', className: 'h3cb-split-slider' });
  const textWithClass = Object.assign(document.createElement('input'), { type: 'text', className: 'h3csp-scrubber' });

  for (const scrubber of [seqScrubber, cmpScrubber, dataScrubber]) {
    assert.equal(isPlaybackScrubber(scrubber), true, `${scrubber.className || 'data-playback-scrubber'} is recognized as playback scrubber`);
    assert.equal(shouldNativeSpacePassThrough(scrubber), false, `${scrubber.className || 'data-playback-scrubber'} allows Space-to-play`);
  }
  assert.equal(isPlaybackScrubber(dataScrubberFalse), false, 'data-playback-scrubber="false" must opt out');
  assert.equal(shouldNativeSpacePassThrough(dataScrubberFalse), true, 'data-playback-scrubber="false" keeps native Space pass-through');
  assert.equal(isPlaybackScrubber(dataScrubberDatasetFalse), false, 'dataset.playbackScrubber="FALSE" must opt out');
  assert.equal(isPlaybackScrubber(splitSlider), false, 'non-scrubber range slider is NOT a playback scrubber');
  assert.equal(shouldNativeSpacePassThrough(splitSlider), true, 'non-scrubber range slider keeps native Space pass-through');
  assert.equal(isPlaybackScrubber(textWithClass), false, 'non-range input is never a playback scrubber');
});

test('WCAG 2.1.4 & 2.1.1: shortcut mode toggle (Off / Require Alt+Shift) gates all 8 character keys, persists, announces, updates badges/labels, and Space activates toolbar buttons', async () => {
  const prevLocalStorage = globalThis.localStorage;
  const store = new Map();
  globalThis.localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => { store.set(k, String(v)); },
    removeItem: (k) => { store.delete(k); },
    clear: () => { store.clear(); },
  };
  const doc = {
    version: 1,
    boxes: [
      { id: 'a', frames: 96, exact: true, cut: true, prompt: 'First clip.', seed: 1 },
      { id: 'b', frames: 48, exact: true, cut: true, prompt: 'Second clip.', seed: 2 },
    ],
  };
  const { studio, editor } = await makeStudioHarness(doc, {
    status: {
      ok: true,
      message: 'Ready',
      boxes: [
        { id: 'a', status: 'done', video: { file: { filename: 'a.mp4', v: '1' } } },
        { id: 'b', status: 'done', video: { file: { filename: 'b.mp4', v: '2' } } },
      ],
    },
  });

  try {
    // 1) Radio group exists at top of shortcutsDialog with 3 modes wired via wireRadioGroup
    const radioGroup = studio._shortcutsModeGroup;
    assert.ok(radioGroup, 'shortcutsDialog renders character shortcut mode radiogroup');
    assert.equal(radioGroup.getAttribute('role'), 'radiogroup');
    const radios = findAll(radioGroup, (n) => n.getAttribute?.('role') === 'radio');
    assert.equal(radios.length, 3);
    const radioByMode = Object.fromEntries(radios.map((r) => [r.dataset.shortcutMode, r]));
    assert.equal(radioByMode.single.getAttribute('aria-checked'), 'true');
    assert.equal(radioByMode.modifier.getAttribute('aria-checked'), 'false');
    assert.equal(radioByMode.off.getAttribute('aria-checked'), 'false');

    // 2) Switch to 'Off' via radio click -> persists, announces, updates button label & <kbd> badges
    studio.openShortcutsDialog();
    radioByMode.off.click();
    assert.equal(studio.shortcutMode(), 'off');
    assert.equal(radioByMode.off.getAttribute('aria-checked'), 'true');
    assert.equal(JSON.parse(localStorage.getItem('h3cx-shortcuts-prefs')).mode, 'off');
    assert.equal(studio.shortcutsButton.getAttribute('aria-label'), 'Keyboard shortcuts (character shortcuts off)');
    assert.match(studio.announcer.politeEl.textContent, /off/i, 'announces Off mode via live announcer');

    // In 'Off' mode, '?' must NOT close shortcutsDialog, while Esc still closes it
    const qInOff = makeKeyEvent('?', studio.shortcutsDialog, { shiftKey: true, code: 'Slash' });
    studio.key(qInOff);
    assert.equal(studio.shortcutsDialog.open, true, '? must not close dialog when mode is Off');
    studio.key(makeKeyEvent('Escape', studio.shortcutsDialog));
    assert.equal(studio.shortcutsDialog.open, false, 'Esc still closes shortcutsDialog when mode is Off');

    // In 'Off' mode, all 8 single-character shortcuts (?, J, K, L, I, O, S, M) are ignored
    const video = studio.activeVideo();
    video.paused = true;
    video.currentTime = 2.0; // frame 48 inside clip 'a'
    studio.syncPlayhead(48);
    const initialBoxCount = editor.state.boxes.length;
    const initialMarkerCount = (editor.state.markers ?? []).length;

    for (const [k, code, extra] of [
      ['?', 'Slash', { shiftKey: true }],
      ['j', 'KeyJ', {}],
      ['k', 'KeyK', {}],
      ['l', 'KeyL', {}],
      ['i', 'KeyI', {}],
      ['o', 'KeyO', {}],
      ['s', 'KeyS', {}],
      ['m', 'KeyM', {}],
    ]) {
      const ev = makeKeyEvent(k, studio.root, { code, ...extra });
      studio.key(ev);
      assert.equal(ev.defaultPrevented, false, `plain '${k}' must not fire in Off mode`);
    }
    assert.equal(studio.shortcutsDialog.open, false);
    assert.equal(studio.shuttleSpeed, 0);
    assert.equal(editor.rangeIn, null);
    assert.equal(editor.rangeOut, null);
    assert.equal(editor.state.boxes.length, initialBoxCount, 'S must not split clip in Off mode');
    assert.equal((editor.state.markers ?? []).length, initialMarkerCount, 'M must not add marker in Off mode');

    // Non-character shortcuts (ArrowRight, ArrowLeft, Alt+X, Ctrl/Cmd+Z, Ctrl/Cmd+K, Delete, Space, Esc) stay active in Off mode
    const beforeFrame = Math.round(video.currentTime * 24);
    const arrowEv = makeKeyEvent('ArrowRight', studio.root);
    studio.key(arrowEv);
    assert.equal(arrowEv.defaultPrevented, true, 'ArrowRight stays active in Off mode');
    assert.equal(Math.round(video.currentTime * 24), beforeFrame + 1);
    const arrowLeftEv = makeKeyEvent('ArrowLeft', studio.root);
    studio.key(arrowLeftEv);
    assert.equal(arrowLeftEv.defaultPrevented, true, 'ArrowLeft stays active in Off mode');
    assert.equal(Math.round(video.currentTime * 24), beforeFrame);

    editor.setRangeIn(10);
    editor.setRangeOut(40);
    const altXEv = makeKeyEvent('x', studio.root, { altKey: true, code: 'KeyX' });
    studio.key(altXEv);
    assert.equal(altXEv.defaultPrevented, true, 'Alt+X stays active in Off mode');
    assert.equal(editor.rangeIn, null);

    let libraryOpened = false;
    const origOpenLibrary = studio.openLibrary.bind(studio);
    studio.openLibrary = () => { libraryOpened = true; };
    const ctrlKEv = makeKeyEvent('k', studio.root, { ctrlKey: true, code: 'KeyK' });
    studio.key(ctrlKEv);
    assert.equal(ctrlKEv.defaultPrevented, true, 'Ctrl+K stays active in Off mode');
    assert.equal(libraryOpened, true);
    studio.openLibrary = origOpenLibrary;

    let undoCalled = false;
    const origUndo = studio.host.undo;
    studio.host.undo = () => { undoCalled = true; };
    const ctrlZEv = makeKeyEvent('z', studio.root, { ctrlKey: true, code: 'KeyZ' });
    studio.key(ctrlZEv);
    assert.equal(ctrlZEv.defaultPrevented, true, 'Ctrl+Z stays active in Off mode');
    assert.equal(undoCalled, true);
    studio.host.undo = origUndo;

    // Space on studio.root still toggles playback in Off mode
    video.paused = true;
    document.activeElement = studio.root;
    const rootSpace = makeKeyEvent(' ', studio.root);
    studio.key(rootSpace);
    assert.equal(rootSpace.defaultPrevented, true, 'Space on studio.root still toggles playback in Off mode');
    assert.equal(video.paused, false);
    studio.togglePlayback();
    assert.equal(video.paused, true);

    // 3) Persistence across page reload (fresh Studio instance reads h3cx-shortcuts-prefs)
    const { studio: reloadedStudio, editor: reloadedEditor } = await makeStudioHarness(doc);
    try {
      assert.equal(reloadedStudio.shortcutMode(), 'off', 'fresh Studio restores persisted Off mode');
      assert.equal(reloadedStudio.shortcutsButton.getAttribute('aria-label'), 'Keyboard shortcuts (character shortcuts off)');
    } finally {
      reloadedStudio.giveBack();
      reloadedEditor.destroy();
    }

    // 4) Switch to 'Require Alt+Shift' -> updates <kbd> badges, button label, and announces
    studio.openShortcutsDialog();
    radioByMode.modifier.click();
    assert.equal(studio.shortcutMode(), 'modifier');
    assert.equal(radioByMode.modifier.getAttribute('aria-checked'), 'true');
    assert.equal(studio.shortcutsButton.getAttribute('aria-label'), 'Keyboard shortcuts (Alt+Shift+?)');
    assert.match(studio.announcer.politeEl.textContent, /Alt\+Shift/i, 'announces Require Alt+Shift via live announcer');

    const modifierRows = findAll(studio._shortcutsGrid, (n) => n.classList?.contains?.('h3cx-shortcuts-row'));
    const splitRow = modifierRows.find((r) => /Split clip/i.test(r.textContent));
    assert.ok(splitRow, 'Split clip row exists in dialog');
    const splitKbds = findAll(splitRow, (n) => n.tagName === 'KBD').map((n) => n.textContent);
    assert.deepEqual(splitKbds, ['Alt', 'Shift', 'S'], 'character shortcut badge updates to Alt + Shift + S');

    // Plain '?' does NOT close dialog in modifier mode, while Alt+Shift+? (even with macOS '¿' + Slash) closes it
    studio.key(makeKeyEvent('?', studio.shortcutsDialog, { shiftKey: true, code: 'Slash' }));
    assert.equal(studio.shortcutsDialog.open, true, 'plain ? must not close dialog in modifier mode');
    studio.key(makeKeyEvent('¿', studio.shortcutsDialog, { altKey: true, shiftKey: true, code: 'Slash' }));
    assert.equal(studio.shortcutsDialog.open, false, 'Alt+Shift+? (macOS event.code Slash) closes dialog in modifier mode');

    // Plain single keys do NOT fire in modifier mode
    for (const [k, code] of [['j', 'KeyJ'], ['k', 'KeyK'], ['l', 'KeyL'], ['i', 'KeyI'], ['o', 'KeyO'], ['s', 'KeyS'], ['m', 'KeyM']]) {
      const ev = makeKeyEvent(k, studio.root, { code });
      studio.key(ev);
      assert.equal(ev.defaultPrevented, false, `plain '${k}' blocked in modifier mode`);
    }

    // Alt+Shift+<key> fires all 8 actions (testing macOS composed key + event.code fallback too)
    // '?' via Alt+Shift+Slash opens & closes dialog
    studio.key(makeKeyEvent('¿', studio.root, { altKey: true, shiftKey: true, code: 'Slash' }));
    assert.equal(studio.shortcutsDialog.open, true, 'Alt+Shift+? opens shortcutsDialog');
    studio.key(makeKeyEvent('¿', studio.shortcutsDialog, { altKey: true, shiftKey: true, code: 'Slash' }));
    assert.equal(studio.shortcutsDialog.open, false);

    // L / J / K shuttle via Alt+Shift + event.code
    studio.key(makeKeyEvent('Ò', studio.root, { altKey: true, shiftKey: true, code: 'KeyL' }));
    assert.equal(studio.shuttleSpeed, 1, 'Alt+Shift+L starts forward shuttle');
    studio.key(makeKeyEvent('', studio.root, { altKey: true, shiftKey: true, code: 'KeyK' }));
    assert.equal(studio.shuttleSpeed, 0, 'Alt+Shift+K stops shuttle');
    studio.key(makeKeyEvent('Ô', studio.root, { altKey: true, shiftKey: true, code: 'KeyJ' }));
    assert.equal(studio.shuttleSpeed, -1, 'Alt+Shift+J starts reverse shuttle');
    studio.key(makeKeyEvent('k', studio.root, { altKey: true, shiftKey: true, code: 'KeyK' }));
    assert.equal(studio.shuttleSpeed, 0);

    // I / O range marking via Alt+Shift
    const inFrame = studio.currentPlayheadFrame();
    studio.key(makeKeyEvent('ˆ', studio.root, { altKey: true, shiftKey: true, code: 'KeyI' }));
    assert.equal(editor.rangeIn, inFrame, 'Alt+Shift+I marks In point');
    studio.stepFrames(17);
    const outFrame = studio.currentPlayheadFrame();
    studio.key(makeKeyEvent('Ø', studio.root, { altKey: true, shiftKey: true, code: 'KeyO' }));
    assert.equal(editor.rangeOut, outFrame, 'Alt+Shift+O marks Out point');

    // M adds marker via Alt+Shift+KeyM
    studio.key(makeKeyEvent('Â', studio.root, { altKey: true, shiftKey: true, code: 'KeyM' }));
    assert.equal((editor.state.markers ?? []).length, initialMarkerCount + 1, 'Alt+Shift+M adds marker');

    // S splits clip via Alt+Shift+KeyS
    const countBeforeSplit = editor.state.boxes.length;
    studio.key(makeKeyEvent('Í', studio.root, { altKey: true, shiftKey: true, code: 'KeyS' }));
    assert.equal(editor.state.boxes.length, countBeforeSplit + 1, 'Alt+Shift+S splits clip');

    // 5) WCAG 2.1.1 Space pass-through on toolbar buttons (projectButton, inspectorToggle, etc.)
    video.paused = true;
    for (const btn of [studio.projectButton, studio.inspectorToggle, studio.shortcutsButton]) {
      document.activeElement = btn;
      const spaceEv = makeKeyEvent(' ', btn);
      studio.key(spaceEv);
      assert.equal(spaceEv.defaultPrevented, false, `Space must pass through on focused ${btn.className || btn.textContent}`);
      assert.equal(video.paused, true, 'Space on focused toolbar <button> must NOT call togglePlayback()');
    }

    // 6) Mode radiogroup uses aria-labelledby pointing to h3cx-shortcuts-mode-label
    assert.equal(studio._shortcutsModeGroup.getAttribute('aria-labelledby'), 'h3cx-shortcuts-mode-label');
    assert.equal(studio._shortcutsModeGroup.getAttribute('aria-label'), null);
  } finally {
    if (prevLocalStorage === undefined) delete globalThis.localStorage;
    else globalThis.localStorage = prevLocalStorage;
    studio.giveBack();
    editor.destroy();
  }
});

test('Studio shortcut edge cases: throwing localStorage getter, Compact Timeline .h3ct-box-select Space-to-play, and playback scrubber vs non-scrubber range sliders', async () => {
  // 1) new Studio() must not crash when globalThis.localStorage getter throws SecurityError
  const origLocalStorageDesc = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  try {
    Object.defineProperty(globalThis, 'localStorage', {
      configurable: true,
      get() {
        const err = new Error('The operation is insecure.');
        err.name = 'SecurityError';
        throw err;
      },
    });
    const { studio: restrictedStudio, editor: restrictedEditor } = await makeStudioHarness({
      version: 1,
      boxes: [{ id: 'a', frames: 48, exact: true, cut: true, prompt: 'Clip.', seed: 1 }],
    });
    try {
      assert.equal(restrictedStudio.shortcutMode(), 'single');
      assert.equal(restrictedStudio.setShortcutMode('off'), 'off');
    } finally {
      restrictedStudio.giveBack();
      restrictedEditor.destroy();
    }
  } finally {
    if (origLocalStorageDesc) Object.defineProperty(globalThis, 'localStorage', origLocalStorageDesc);
    else delete globalThis.localStorage;
  }

  // 2) Compact Timeline real focusable .h3ct-box-select <button> keeps Space-to-play,
  //    and playback scrubbers allow Space + J/K/L while blocking Delete/S/I/O/M/?
  const doc = {
    version: 1,
    boxes: [
      { id: 'a', frames: 96, exact: true, cut: true, prompt: 'First clip.', seed: 1 },
      { id: 'b', frames: 48, exact: true, cut: true, prompt: 'Second clip.', seed: 2 },
    ],
  };
  const { studio, editor } = await makeStudioHarness(doc, {
    status: {
      ok: true,
      message: 'Ready',
      boxes: [
        { id: 'a', status: 'done', video: { file: { filename: 'a.mp4', v: '1' } } },
        { id: 'b', status: 'done', video: { file: { filename: 'b.mp4', v: '2' } } },
      ],
    },
  });

  try {
    studio.setShortcutMode('single', { announce: false });
    editor.renderTrack();
    const compactSelectBtn = findAll(editor.trackEl, (n) => n.tagName === 'BUTTON' && n.classList?.contains?.('h3ct-box-select'))[0];
    assert.ok(compactSelectBtn, 'Compact Timeline renders real focusable <button class="h3ct-box-select">');

    const video = studio.activeVideo();
    video.paused = true;
    video.currentTime = 2.0;
    studio.syncPlayhead(48);

    // Space on focused .h3ct-box-select toggles playback
    document.activeElement = compactSelectBtn;
    const clipSpace = makeKeyEvent(' ', compactSelectBtn);
    studio.key(clipSpace);
    assert.equal(clipSpace.defaultPrevented, true, 'Space on focused .h3ct-box-select prevents default');
    assert.equal(video.paused, false, 'Space on focused .h3ct-box-select starts playback');
    studio.togglePlayback();
    assert.equal(video.paused, true);

    // Playback scrubbers (.h3csp-scrubber, .h3ccmp-scrubber, [data-playback-scrubber]) allow Space and J/K/L
    const seqScrubber = Object.assign(document.createElement('input'), { type: 'range', className: 'h3csp-scrubber' });
    const cmpScrubber = Object.assign(document.createElement('input'), { type: 'range', className: 'h3ccmp-scrubber' });
    const dataScrubber = Object.assign(document.createElement('input'), { type: 'range' });
    dataScrubber.setAttribute('data-playback-scrubber', '');

    for (const scrubber of [seqScrubber, cmpScrubber, dataScrubber]) {
      video.paused = true;
      document.activeElement = scrubber;

      // Space toggles playback
      const sp = makeKeyEvent(' ', scrubber);
      studio.key(sp);
      assert.equal(sp.defaultPrevented, true, `Space works on ${scrubber.className || 'data-playback-scrubber'}`);
      assert.equal(video.paused, false);
      studio.togglePlayback();

      // L / K / J shuttle work on playback scrubber
      const lEv = makeKeyEvent('l', scrubber, { code: 'KeyL' });
      studio.key(lEv);
      assert.equal(lEv.defaultPrevented, true);
      assert.equal(studio.shuttleSpeed, 1);
      const kEv = makeKeyEvent('k', scrubber, { code: 'KeyK' });
      studio.key(kEv);
      assert.equal(kEv.defaultPrevented, true);
      assert.equal(studio.shuttleSpeed, 0);
      const jEv = makeKeyEvent('j', scrubber, { code: 'KeyJ' });
      studio.key(jEv);
      assert.equal(jEv.defaultPrevented, true);
      assert.equal(studio.shuttleSpeed, -1);
      studio.shuttle(0);

      // Delete, Backspace, S, I, O, M, ? remain strictly blocked on playback scrubber
      const boxCountBefore = editor.state.boxes.length;
      for (const [k, code] of [['Delete', 'Delete'], ['Backspace', 'Backspace'], ['s', 'KeyS'], ['i', 'KeyI'], ['o', 'KeyO'], ['m', 'KeyM'], ['?', 'Slash']]) {
        const blockedEv = makeKeyEvent(k, scrubber, { code });
        studio.key(blockedEv);
        assert.equal(blockedEv.defaultPrevented, false, `'${k}' must stay blocked on playback scrubber`);
      }
      assert.equal(editor.state.boxes.length, boxCountBefore, 'Delete/S on scrubber must not delete or split clips');
      assert.equal(studio.shortcutsDialog.open, false);
    }

    // In 'off' mode, J/K/L on playback scrubber are blocked while Space still works
    studio.setShortcutMode('off', { announce: false });
    document.activeElement = seqScrubber;
    const jInOff = makeKeyEvent('j', seqScrubber, { code: 'KeyJ' });
    studio.key(jInOff);
    assert.equal(jInOff.defaultPrevented, false, 'J on scrubber respects Off mode');
    assert.equal(studio.shuttleSpeed, 0);
    video.paused = true;
    const spInOff = makeKeyEvent(' ', seqScrubber);
    studio.key(spInOff);
    assert.equal(spInOff.defaultPrevented, true, 'Space on scrubber still works in Off mode');
    assert.equal(video.paused, false);
    studio.togglePlayback();

    // Non-scrubber range sliders (e.g. BridgePanel.splitSlider, PatchInspector duck-gain, VisualMemoryDiagrams pinned-frame)
    // remain strictly protected from Space, J/K/L, and Delete/Backspace
    studio.setShortcutMode('single', { announce: false });
    const nonScrubberSliders = [
      Object.assign(document.createElement('input'), { type: 'range', className: 'h3cb-split-slider' }),
      Object.assign(document.createElement('input'), { type: 'range', className: 'h3cp-duck-gain' }),
      Object.assign(document.createElement('input'), { type: 'range', className: 'h3cv-pin-frame' }),
    ];
    for (const slider of nonScrubberSliders) {
      video.paused = true;
      document.activeElement = slider;
      const boxCountBefore = editor.state.boxes.length;
      for (const [k, code] of [[' ', 'Space'], ['j', 'KeyJ'], ['k', 'KeyK'], ['l', 'KeyL'], ['Delete', 'Delete'], ['Backspace', 'Backspace']]) {
        const ev = makeKeyEvent(k, slider, { code });
        studio.key(ev);
        assert.equal(ev.defaultPrevented, false, `'${k}' must stay blocked on non-scrubber range slider ${slider.className}`);
      }
      assert.equal(video.paused, true, `Space must not toggle playback on ${slider.className}`);
      assert.equal(studio.shuttleSpeed, 0, `J/K/L must not shuttle on ${slider.className}`);
      assert.equal(editor.state.boxes.length, boxCountBefore, `Delete/Backspace must not delete clip on ${slider.className}`);
    }

    // 3) Disabled shortcut row CSS does not use whole-row opacity:.65 (WCAG 1.4.3 contrast >= 4.5:1 on "Off" badge)
    const studioSrc = readWeb('h3c_studio.mjs');
    assert.doesNotMatch(studioSrc, /\.h3cx-shortcuts-row\.is-disabled\s*\{\s*opacity\s*:/, 'disabled shortcut rows must not dim the whole row with opacity');
  } finally {
    studio.giveBack();
    editor.destroy();
  }
});

test('Grab Frame transport action: enables without In/Out range, supports accessible menu navigation, saves to state.pictures with readOnly guard, handles all view/player modes, deferred blob revoke, ready events, host-switch cancellation, and Expanded Timeline notices', async () => {
  const doc = {
    version: 1,
    boxes: [
      { id: 'a', frames: 73, trim_in: 10, trim_out: 60, cut: true, prompt: 'Rendered clip.', seed: 1 },
      { id: 'b', frames: 56, cut: true, prompt: 'Unrendered clip.', seed: 2 },
    ],
  };
  const { studio, editor } = await makeStudioHarness(doc, {
    status: {
      ok: true,
      message: 'done',
      full_video: { file: { filename: 'full.mp4' } },
      full_video_clock: [[0, 50, 0, 1]],
      boxes: [
        { id: 'a', status: 'done', video: { file: { filename: 'a.mp4', v: 'T1' }, frames: 73, fps: 24 } },
        { id: 'b', status: 'missing' },
      ],
    },
  });

  const origCreateElement = document.createElement.bind(document);
  const origCreateObjectURL = URL.createObjectURL;
  const origRevokeObjectURL = URL.revokeObjectURL;
  const origSetTimeout = globalThis.setTimeout;

  try {
    const { STUDIO_SHORTCUTS } = await import('../../web/h3c_studio.mjs');
    const shiftGEntry = STUDIO_SHORTCUTS.flatMap((g) => g.items).find(
      (item) => item.keys.join('+') === 'Shift+G',
    );
    assert.ok(shiftGEntry, 'STUDIO_SHORTCUTS must document Shift+G');

    const tr = studio.transport;
    const grabBtn = studio.grabFrameButton;
    assert.ok(grabBtn, 'Studio exposes unified frame-capture / grab button on StageTransport');
    assert.equal(grabBtn.dataset.actionId, 'frame-capture');
    assert.equal(tr.extraActions.has('grab-frame'), false, 'Duplicate grab-frame transport button is consolidated into frame-capture');
    assert.equal(grabBtn.getAttribute('aria-haspopup'), 'dialog');
    assert.equal(grabBtn.getAttribute('aria-expanded'), 'false');
    assert.equal(studio.root.contains(studio.grabFrameMenu), true, '.h3c-tr-menu must mount inside Studio.root');
    assert.equal(tr.root.contains(studio.grabFrameMenu), false, '.h3c-tr-menu must mount outside .h3c-transport to avoid overflow clipping');

    // 1) Enabled without any In/Out range when playhead is on rendered clip 'a'
    editor.clearRange();
    editor.playheadFrame = 15; // clip 'a' starts at 0, trim_in = 10 -> local frame = 25
    studio.syncTransport();
    const audioBtn = tr.extraActions.get('audio-patch')?.button;
    const fixBtn = tr.extraActions.get('fix-still-frame')?.button;
    assert.equal(audioBtn.disabled, true, 'audio-patch stays disabled without range');
    assert.equal(fixBtn.disabled, true, 'fix-still-frame stays disabled without range');
    assert.equal(grabBtn.disabled, false, 'unified Capture button must be enabled without In/Out range on rendered clip');
    assert.equal(studio.grabFrameSaveItem.textContent, 'Save to Slots', 'Save menu item must be labeled Save to Slots');
    assert.equal(studio.grabFrameSaveItem.title, 'Save the current frame to Slots (@image17+)', 'Save to Slots tooltip must reference Slots');
    assert.match(grabBtn.title, /Shift\+G to download PNG/, 'single shortcutMode shows Shift+G in unified capture button tooltip');
    assert.match(studio.grabFrameDownloadItem.title, /\(Shift\+G\)$/, 'single shortcutMode shows Shift+G in Download PNG tooltip');

    // 2) Accessible popover menu keyboard navigation, fixed viewport positioning, flip-up, and scroll/resize/minimize dismissal
    const origTriggerRect = grabBtn.getBoundingClientRect;
    const origMenuRect = studio.grabFrameMenu.getBoundingClientRect;
    const origInnerW = globalThis.window?.innerWidth;
    const origInnerH = globalThis.window?.innerHeight;
    if (globalThis.window) {
      globalThis.window.innerWidth = 800;
      globalThis.window.innerHeight = 600;
    }
    grabBtn.getBoundingClientRect = () => ({ top: 200, bottom: 232, left: 680, right: 780, width: 100, height: 32 });
    studio.grabFrameMenu.getBoundingClientRect = () => ({ top: 0, bottom: 72, left: 0, right: 170, width: 170, height: 72 });
    try {
      studio.openGrabFrameMenu();
      assert.equal(studio.grabFrameMenu.hidden, false, 'opening Grab frame popover menu shows menu');
      assert.equal(grabBtn.getAttribute('aria-expanded'), 'true');
      assert.equal(studio.grabFrameMenu.style.position, 'fixed', 'portaled menu uses fixed positioning');
      assert.equal(studio.grabFrameMenu.style.top, '236px', 'menu positions 4px below trigger by default');
      assert.equal(studio.grabFrameMenu.style.left, '610px', 'menu right-aligns to trigger within viewport');
      assert.equal(studio.grabFrameMenu.dataset.placement, 'bottom');

      // Flip above trigger when near bottom viewport edge (e.g. short-landscape)
      grabBtn.getBoundingClientRect = () => ({ top: 550, bottom: 582, left: 680, right: 780, width: 100, height: 32 });
      studio._positionGrabFrameMenu();
      assert.equal(studio.grabFrameMenu.dataset.placement, 'top', 'menu flips above trigger near bottom edge');
      assert.equal(studio.grabFrameMenu.style.top, '474px', 'flipped menu positions above trigger');

      // Pointerdown inside grabFrameMenu or grabFrameButton keeps menu open; outside closes it
      assert.equal(typeof studio._onGrabFrameMenuOutside, 'function', 'openGrabFrameMenu registers outside pointerdown handler');
      studio._onGrabFrameMenuOutside({ target: studio.grabFrameSaveItem });
      assert.equal(studio.grabFrameMenu.hidden, false, 'pointerdown inside portaled menu must not close it');
      studio._onGrabFrameMenuOutside({ target: grabBtn });
      assert.equal(studio.grabFrameMenu.hidden, false, 'pointerdown on trigger must not prematurely close via outside handler');
      studio._onGrabFrameMenuOutside({ target: studio.root });
      assert.equal(studio.grabFrameMenu.hidden, true, 'pointerdown outside trigger and menu closes menu');

      // Transport scroll and timeline dock (.h3cx-track) vertical scroll dismiss open menu
      studio.openGrabFrameMenu();
      assert.equal(studio.grabFrameMenu.hidden, false);
      tr.root.dispatchEvent({ type: 'scroll' });
      assert.equal(studio.grabFrameMenu.hidden, true, '.h3c-transport scroll dismisses open menu');

      const trackScrollListeners = new Set();
      const origTrackAdd = studio.track.addEventListener.bind(studio.track);
      const origTrackRemove = studio.track.removeEventListener.bind(studio.track);
      studio.track.addEventListener = (type, fn, opts) => {
        if (type === 'scroll') trackScrollListeners.add(fn);
        return origTrackAdd(type, fn, opts);
      };
      studio.track.removeEventListener = (type, fn, opts) => {
        if (type === 'scroll') trackScrollListeners.delete(fn);
        return origTrackRemove(type, fn, opts);
      };
      try {
        studio.openGrabFrameMenu();
        assert.equal(studio.grabFrameMenu.hidden, false);
        assert.equal(trackScrollListeners.size, 1, 'openGrabFrameMenu attaches passive scroll listener on .h3cx-track');
        studio.track.dispatchEvent({ type: 'scroll' });
        assert.equal(studio.grabFrameMenu.hidden, true, '.h3cx-track vertical scroll dismisses open menu');
        assert.equal(trackScrollListeners.size, 0, 'closeGrabFrameMenu cleans up .h3cx-track scroll listener');
      } finally {
        studio.track.addEventListener = origTrackAdd;
        studio.track.removeEventListener = origTrackRemove;
      }

      // Window resize dismisses open menu and removes listener on close
      const origWinAdd = globalThis.window?.addEventListener;
      const origWinRemove = globalThis.window?.removeEventListener;
      const winResizeListeners = new Set();
      if (globalThis.window) {
        globalThis.window.addEventListener = (type, fn) => { if (type === 'resize') winResizeListeners.add(fn); };
        globalThis.window.removeEventListener = (type, fn) => { if (type === 'resize') winResizeListeners.delete(fn); };
      }
      try {
        studio.openGrabFrameMenu();
        assert.equal(studio.grabFrameMenu.hidden, false);
        assert.equal(winResizeListeners.size, 1, 'openGrabFrameMenu attaches window resize listener');
        for (const fn of [...winResizeListeners]) fn({ type: 'resize' });
        assert.equal(studio.grabFrameMenu.hidden, true, 'window resize dismisses open menu');
        assert.equal(winResizeListeners.size, 0, 'closeGrabFrameMenu cleans up window resize listener');
      } finally {
        if (globalThis.window) {
          globalThis.window.addEventListener = origWinAdd;
          globalThis.window.removeEventListener = origWinRemove;
        }
      }

      // No-op studio.refresh() / applyTimelineMinimized() keeps open menu open; real minimize/expand/mobile-page transitions dismiss it
      studio.openGrabFrameMenu();
      assert.equal(studio.grabFrameMenu.hidden, false);
      studio.applyTimelineMinimized();
      assert.equal(studio.grabFrameMenu.hidden, false, 'no-op applyTimelineMinimized keeps open menu open');
      studio.refresh();
      assert.equal(studio.grabFrameMenu.hidden, false, 'routine no-op studio.refresh() keeps open Grab Frame menu open');

      studio.layout.minimized = true;
      studio.applyTimelineMinimized();
      assert.equal(studio.grabFrameMenu.hidden, true, 'actual minimize transition dismisses open menu');
      studio.layout.minimized = false;
      studio.applyTimelineMinimized();

      // Direct applyTimelineExpanded() transition dismisses open menu (while no-op keeps it open)
      studio.openGrabFrameMenu();
      studio.applyTimelineExpanded();
      assert.equal(studio.grabFrameMenu.hidden, false, 'no-op applyTimelineExpanded keeps open menu open');
      studio.layout.expanded = true;
      studio.applyTimelineExpanded();
      assert.equal(studio.grabFrameMenu.hidden, true, 'direct applyTimelineExpanded entering expanded mode dismisses open menu');
      studio.openGrabFrameMenu();
      studio.layout.expanded = false;
      studio.applyTimelineExpanded();
      assert.equal(studio.grabFrameMenu.hidden, true, 'direct applyTimelineExpanded exiting expanded mode dismisses open menu');

      // Mobile page change dismisses open menu (while no-op same page keeps it open)
      const prevMobilePage = studio.mobilePage;
      studio.openGrabFrameMenu();
      studio.setMobilePage(prevMobilePage);
      assert.equal(studio.grabFrameMenu.hidden, false, 'no-op setMobilePage keeps open menu open');
      studio.setMobilePage(prevMobilePage === 'clip' ? 'viewer' : 'clip');
      assert.equal(studio.grabFrameMenu.hidden, true, 'setMobilePage change dismisses open menu');
      studio.setMobilePage(prevMobilePage);
    } finally {
      grabBtn.getBoundingClientRect = origTriggerRect;
      studio.grabFrameMenu.getBoundingClientRect = origMenuRect;
      if (globalThis.window) {
        if (origInnerW !== undefined) globalThis.window.innerWidth = origInnerW;
        if (origInnerH !== undefined) globalThis.window.innerHeight = origInnerH;
      }
    }

    studio.openGrabFrameMenu();
    assert.equal(studio.grabFrameMenu.hidden, false, 'opening Grab frame popover menu shows menu');
    assert.equal(grabBtn.getAttribute('aria-expanded'), 'true');
    assert.equal(studio.grabFrameMenu.getAttribute('role'), 'menu');
    assert.equal(studio.grabFrameDownloadItem.getAttribute('role'), 'menuitem');
    assert.equal(studio.grabFrameSaveItem.getAttribute('role'), 'menuitem');
    assert.equal(document.activeElement, studio.grabFrameDownloadItem, 'opening menu focuses first item');

    studio.grabFrameMenu.dispatchEvent(makeKeyEvent('ArrowDown', studio.grabFrameDownloadItem, { bubbles: false }));
    assert.equal(document.activeElement, studio.grabFrameSaveItem, 'ArrowDown moves focus to Save to Slots');
    studio.grabFrameMenu.dispatchEvent(makeKeyEvent('ArrowUp', studio.grabFrameSaveItem, { bubbles: false }));
    assert.equal(document.activeElement, studio.grabFrameDownloadItem, 'ArrowUp wraps/moves focus back to Download PNG');
    studio.grabFrameMenu.dispatchEvent(makeKeyEvent('End', studio.grabFrameDownloadItem, { bubbles: false }));
    assert.equal(document.activeElement, studio.grabFrameSaveItem, 'End focuses last menu item');
    studio.grabFrameMenu.dispatchEvent(makeKeyEvent('Home', studio.grabFrameSaveItem, { bubbles: false }));
    assert.equal(document.activeElement, studio.grabFrameDownloadItem, 'Home focuses first menu item');

    const escEvent = makeKeyEvent('Escape', studio.grabFrameDownloadItem, { bubbles: false });
    studio.grabFrameMenu.dispatchEvent(escEvent);
    assert.equal(escEvent.stopped, true, 'Escape on menu stops propagation');
    assert.equal(studio.grabFrameMenu.hidden, true, 'Escape closes menu');
    assert.equal(grabBtn.getAttribute('aria-expanded'), 'false');
    assert.equal(document.activeElement, grabBtn, 'Escape restores focus to trigger button');

    // Re-open and verify Studio.key Escape also closes the menu without closing Studio
    studio.openGrabFrameMenu();
    assert.equal(studio.grabFrameMenu.hidden, false);
    studio.key(makeKeyEvent('Escape', studio.root));
    assert.equal(studio.grabFrameMenu.hidden, true, 'Studio.key Escape closes open Grab frame menu');
    assert.equal(document.activeElement, grabBtn, 'Studio.key Escape restores focus to trigger button');

    // 3) Track anchor downloads, announcements, commits, undoSteps, and mock host helpers
    const downloads = [];
    const extractedPayloads = [];
    const uploadedPictures = [];
    const revokedUrls = [];
    const scheduledRevokes = [];
    const announcements = [];
    let undoSteps = 0;
    let commitCount = 0;
    let nextExtractDeferred = null;

    const origCommit = editor.commit.bind(editor);
    editor.commit = (...args) => {
      commitCount += 1;
      return origCommit(...args);
    };
    editor.host.undoStep = () => { undoSteps += 1; };

    const origAnnounce = studio.announcer?.announce?.bind(studio.announcer);
    if (studio.announcer) {
      studio.announcer.announce = (text, opts) => {
        announcements.push({ text, opts });
        return origAnnounce?.(text, opts);
      };
    }

    editor.host.extractPatchFrame = async (payload) => {
      extractedPayloads.push(payload);
      if (nextExtractDeferred) {
        const p = nextExtractDeferred;
        nextExtractDeferred = null;
        return p;
      }
      return {
        ok: true,
        file: { filename: `grab_${payload.box}_f${payload.frame}.png`, subfolder: 'h3_previews', type: 'output' },
        frame: payload.frame,
        width: 1280,
        height: 720,
      };
    };
    editor.host.uploadPicture = async (file) => {
      uploadedPictures.push(file);
      return { file: { filename: 'uploaded_canvas.png', subfolder: 'h3_pictures', type: 'input' } };
    };

    const canvasCalls = [];
    let canvasSecurityError = false;
    document.createElement = (tag) => {
      const node = origCreateElement(tag);
      if (tag === 'a') {
        node.click = () => downloads.push({ href: node.href, download: node.download });
      } else if (tag === 'canvas') {
        node.getContext = (kind) => {
          if (kind !== '2d') return null;
          return {
            drawImage: (...args) => canvasCalls.push(args),
          };
        };
        node.toBlob = (cb) => {
          if (canvasSecurityError) {
            const err = new Error('Tainted canvases may not be exported.');
            err.name = 'SecurityError';
            throw err;
          }
          cb(new Blob(['png-bytes'], { type: 'image/png' }));
        };
      }
      return node;
    };
    URL.createObjectURL = () => 'blob:grab-frame-test';
    URL.revokeObjectURL = (url) => { revokedUrls.push(url); };
    globalThis.setTimeout = (fn, ms, ...args) => {
      if (ms === 1000) {
        scheduledRevokes.push({ fn, ms });
        return { unref() {} };
      }
      return origSetTimeout(fn, ms, ...args);
    };

    // Download PNG via extractPatchFrame with trim_in (playhead=15, trim_in=10 => frame=25)
    // Verify _announceGrabStatus routes to statusToast and preserves active showActivity() banner
    editor.setPlayhead(15);
    studio.seekTimeline(15);
    studio.showActivity({ text: 'Still Batch running (2/5)…', onStop: () => {} });
    const dlFile = await studio.grabCurrentFrame({ mode: 'download' });
    assert.equal(dlFile.filename, 'grab_a_f25.png');
    assert.equal(extractedPayloads.length, 1);
    assert.equal(extractedPayloads[0].box, 'a');
    assert.equal(extractedPayloads[0].frame, 25);
    assert.equal(downloads.length, 1);
    assert.equal(downloads[0].download, 'clip_1_f25.png');
    assert.match(downloads[0].href, /grab_a_f25\.png/);
    assert.match(studio.pinNote.textContent, /Downloaded Clip 1 frame f25/);
    assert.match(studio.statusToastText.textContent, /Downloaded Clip 1 frame f25/, 'confirmation surfaces in visible Studio statusToast for Expanded Timeline');
    assert.equal(studio.writerMessage.textContent, 'Still Batch running (2/5)…', 'grab status toast must not overwrite active showActivity banner');
    studio.showActivity({});
    assert.ok(announcements.some((a) => /Downloaded Clip 1 frame f25/.test(a.text) && a.opts?.politeness === 'polite'), 'confirmation announced via live announcer');

    // Clamp clip-local frame to [0, played - 1] when playhead is at end of trimmed clip
    const savedClipB = editor.state.boxes.pop();
    editor.state.boxes[0].trim_in = 70;
    editor.state.boxes[0].trim_out = 73;
    editor.playheadFrame = 3; // 70 + 3 = 73 -> clamps to played - 1 = 72
    const clampedFile = await studio.grabCurrentFrame({ mode: 'download' });
    assert.equal(clampedFile.filename, 'grab_a_f72.png');
    assert.equal(extractedPayloads.at(-1).frame, 72, 'clip-local frame must clamp to [0, played - 1]');
    editor.state.boxes.push(savedClipB);
    editor.state.boxes[0].trim_in = 10;
    editor.state.boxes[0].trim_out = 60;
    editor.playheadFrame = 15;

    // 4) Save to Slots saves directly into serialized state.pictures with commit + undo, without duplicate upload,
    //    and auto-reveals + scrolls the Slots sidebar on desktop viewports
    const origConnected = editor.host.connected.bind(editor.host);
    editor.host.connected = () => {
      const base = origConnected();
      const picRefs = (editor.state.pictures ?? []).map((p) => ({
        name: p.slot,
        title: p.title || p.file?.filename || p.slot,
        file: p.file?.filename,
        preview: `/view?filename=${p.file?.filename}`,
        studio: true,
      }));
      return { ...base, images: [...(base.images ?? []), ...picRefs] };
    };
    const scrolledSlots = [];
    const origRenderRefmods = editor.renderRefmods.bind(editor);
    editor.renderRefmods = (...args) => {
      const result = origRenderRefmods(...args);
      const walk = (node) => {
        if (!node) return;
        if (node.dataset?.name && (node.classList?.contains?.('h3cr-card') || /\bh3cr-card\b/.test(node.className || ''))) {
          node.scrollIntoView = (opts) => scrolledSlots.push({ slot: node.dataset.name, opts });
        }
        for (const child of node.children ?? []) walk(child);
      };
      walk(editor.referencesEl);
      return result;
    };

    studio.setReferencesVisible(false, { user: true });
    assert.equal(studio.referencesVisible, false, 'Slots sidebar starts collapsed before Save to Slots');
    const commitsBefore = commitCount;
    const undoBefore = undoSteps;
    const savedFile = await studio.grabCurrentFrame({ mode: 'slots' });
    assert.equal(savedFile.filename, 'grab_a_f25.png');
    assert.equal(savedFile.slot, 'image17');
    assert.equal(uploadedPictures.length, 0, 'Save to Slots for extracted clip frame must not re-upload');
    assert.equal(editor.state.pictures.length, 1);
    assert.equal(editor.state.pictures[0].slot, 'image17');
    assert.equal(editor.state.pictures[0].file.filename, 'grab_a_f25.png');
    assert.equal(editor.state.pictures[0].title, 'Clip 1 · f25');
    assert.equal(commitCount, commitsBefore + 1, 'Save to Slots must commit timeline state');
    assert.equal(undoSteps, undoBefore + 1, 'Save to Slots must record an undo step');
    assert.match(studio.statusToastText.textContent, /Saved Clip 1 frame f25 to Slots \(@image17\)\./);
    assert.equal(/Stills/i.test(studio.statusToastText.textContent), false, 'confirmation toast must not mention Stills');
    assert.equal(studio.referencesVisible, true, 'Save to Slots on desktop reveals collapsed Slots sidebar');
    assert.equal(studio.library.hidden, false, 'Slots sidebar container is unhidden on desktop save');
    assert.equal(scrolledSlots.at(-1)?.slot, 'image17', 'newly added @image17 slot card is scrolled into view');

    // Narrow and mobile viewports must NOT auto-open Slots sidebar or switch away from viewer
    studio.setReferencesVisible(false, { user: false });
    const prevInnerWidth = globalThis.innerWidth;
    globalThis.innerWidth = 720;
    try {
      const narrowSaved = await studio.grabCurrentFrame({ mode: 'slots' });
      assert.equal(narrowSaved.slot, 'image18');
      assert.equal(studio.referencesVisible, false, 'narrow viewport (<900px) must not auto-reveal Slots sidebar');
    } finally {
      globalThis.innerWidth = prevInnerWidth;
    }
    const prevMobileMedia = studio.mobileMedia;
    const prevMobilePageForGrab = studio.mobilePage;
    studio.mobileMedia = { matches: true, addEventListener() {}, removeEventListener() {} };
    studio.setMobilePage('viewer');
    try {
      const mobileSaved = await studio.grabCurrentFrame({ mode: 'slots' });
      assert.equal(mobileSaved.slot, 'image19');
      assert.equal(studio.referencesVisible, false, 'mobile viewport must not auto-reveal Slots sidebar');
      assert.equal(studio.mobilePage, 'viewer', 'mobile viewport must stay on viewer after saving to Slots');
    } finally {
      studio.mobileMedia = prevMobileMedia;
      studio.setMobilePage(prevMobilePageForGrab);
      editor.state.pictures = editor.state.pictures.slice(0, 1);
    }

    // Read-only timeline disables Save to Slots while keeping Download PNG enabled
    editor.state.requires = ['future-feature-x'];
    studio.syncTransport();
    assert.equal(studio.grabFrameSaveItem.disabled, true, 'Save to Slots disabled on read-only timeline');
    assert.equal(studio.grabFrameSaveItem.title, 'Saving to Slots is disabled on read-only timelines', 'read-only Save to Slots tooltip matches contract');
    assert.equal(studio.grabFrameDownloadItem.disabled, false, 'Download PNG stays enabled on read-only timeline');
    const roSaved = await studio.grabCurrentFrame({ mode: 'slots' });
    assert.equal(roSaved, null, 'Save to Slots rejected on read-only timeline');
    assert.match(studio.statusToastText.textContent, /Saving to Slots is unavailable on read-only timelines\./);
    assert.equal(editor.state.pictures.length, 1, 'read-only Save to Slots must not mutate state.pictures');
    const roDl = await studio.grabCurrentFrame({ mode: 'download' });
    assert.equal(roDl.filename, 'grab_a_f25.png', 'Download PNG still works on read-only timeline');
    delete editor.state.requires;
    studio.syncTransport();
    assert.equal(studio.grabFrameSaveItem.disabled, false, 'Save to Slots re-enables when editable');
    assert.equal(studio.grabFrameSaveItem.title, 'Save the current frame to Slots (@image17+)', 'editable Save to Slots tooltip restores');

    // 5) Busy flag guards concurrent grabs
    let resolveDeferred;
    nextExtractDeferred = new Promise((resolve) => { resolveDeferred = resolve; });
    const inFlight = studio.grabCurrentFrame({ mode: 'download' });
    assert.equal(studio._grabFrameBusy, true);
    assert.equal(grabBtn.disabled, true, 'button disables while grab is in flight');
    const second = await studio.grabCurrentFrame({ mode: 'download' });
    assert.equal(second, null, 'concurrent grab must be ignored while busy');
    resolveDeferred({ ok: true, file: { filename: 'grab_a_f25.png', subfolder: 'h3_previews', type: 'output' } });
    await inFlight;
    assert.equal(studio._grabFrameBusy, false);
    assert.equal(grabBtn.disabled, false);

    // 6) Unrendered clip + ready events (loadeddata / canplay / emptied) + deferred URL.revokeObjectURL
    studio.showVideo('/view?filename=preview.mp4', { view: 'full', box: 'a' });
    editor.playheadFrame = 60; // inside unrendered clip 'b' (50..106)
    const video = studio.activeVideo();
    assert.ok(video);
    video.readyState = 0;
    video.videoWidth = 0;
    video.videoHeight = 0;
    studio.syncTransport();
    assert.equal(grabBtn.disabled, true, 'disabled on unrendered clip when video is not ready');
    assert.match(grabBtn.title, /unavailable/i, 'disabled button exposes clear tooltip');

    // Video finishes loading first frame -> loadeddata event automatically re-enables Grab frame
    video.readyState = 2;
    video.videoWidth = 640;
    video.videoHeight = 360;
    video.dispatchEvent({ type: 'loadeddata' });
    assert.equal(grabBtn.disabled, false, 'loadeddata re-enables grab-frame without manual scrub');

    // emptied disables it again; canplay re-enables it
    video.readyState = 0;
    video.dispatchEvent({ type: 'emptied' });
    assert.equal(grabBtn.disabled, true, 'emptied disables grab-frame');
    video.readyState = 3;
    video.dispatchEvent({ type: 'canplay' });
    assert.equal(grabBtn.disabled, false, 'canplay re-enables grab-frame');

    const prevExtractCount = extractedPayloads.length;
    const revokesBefore = revokedUrls.length;
    const scheduledBefore = scheduledRevokes.length;
    const canvasDl = await studio.grabCurrentFrame({ mode: 'download' });
    assert.equal(canvasDl.source, 'canvas');
    assert.equal(extractedPayloads.length, prevExtractCount, 'canvas fallback must not call extractPatchFrame');
    assert.equal(canvasCalls.length, 1);
    assert.equal(downloads.at(-1).download, 'frame_f60.png');
    assert.equal(downloads.at(-1).href, 'blob:grab-frame-test');
    assert.equal(revokedUrls.length, revokesBefore, 'URL.revokeObjectURL must NOT be called synchronously after anchor.click()');
    assert.equal(scheduledRevokes.length, scheduledBefore + 1, 'URL.revokeObjectURL must be deferred via setTimeout(..., 1000)');
    scheduledRevokes.at(-1).fn();
    assert.equal(revokedUrls.at(-1), 'blob:grab-frame-test', 'deferred timer revokes object URL');

    // Canvas Save to Slots (also verifying backward-compatible mode: 'stills' alias) uploads via uploadPicture and saves into state.pictures
    const canvasSaved = await studio.grabCurrentFrame({ mode: 'stills' });
    assert.equal(canvasSaved.filename, 'uploaded_canvas.png');
    assert.equal(canvasSaved.slot, 'image18');
    assert.equal(uploadedPictures.length, 1, 'canvas Save to Slots uploads via uploadPicture');
    assert.equal(editor.state.pictures.length, 2);
    assert.equal(editor.state.pictures[1].slot, 'image18');
    assert.equal(editor.state.pictures[1].title, 'Frame f60');
    assert.match(studio.statusToastText.textContent, /Saved frame f60 to Slots \(@image18\)\./);

    // 7) View / layer / box / SequencePlayer gap / ComparePlayer videoA fallback rules
    editor.playheadFrame = 15; // playhead is on rendered clip 'a'
    for (const nonBaseView of ['chosen', 'candidate', 'bridge', 'compare']) {
      studio.view = nonBaseView;
      const before = extractedPayloads.length;
      const res = await studio.grabCurrentFrame({ mode: 'download' });
      assert.equal(res.source, 'canvas', `${nonBaseView} view must use canvas capture, not extractPatchFrame`);
      assert.equal(extractedPayloads.length, before, `${nonBaseView} view must not call extractPatchFrame`);
    }

    // Non-base video layer in take view uses canvas capture
    studio.view = 'take';
    const origPickedLayer = editor.pickedLayer;
    editor.pickedLayer = () => ({ id: 'layer-1' });
    const beforeLayer = extractedPayloads.length;
    const layerRes = await studio.grabCurrentFrame({ mode: 'download' });
    assert.equal(layerRes.source, 'canvas', 'non-base video layer must use canvas capture');
    assert.equal(extractedPayloads.length, beforeLayer);
    editor.pickedLayer = origPickedLayer;

    // Mismatched take view (displayed box 'b' while playhead is on clip 'a') uses canvas capture
    video.dataset.view = 'take';
    video.dataset.box = 'b';
    const beforeMismatch = extractedPayloads.length;
    const mismatchRes = await studio.grabCurrentFrame({ mode: 'download' });
    assert.equal(mismatchRes.source, 'canvas', 'mismatched take box must use canvas capture');
    assert.equal(extractedPayloads.length, beforeMismatch);
    video.dataset.box = 'a';

    // SequencePlayer on a gap segment returns null from _activeCaptureVideo and _resolveClipGrabTarget
    const origIsSeq = studio._isSequenceMounted.bind(studio);
    const origSeqPlayer = studio.sequencePlayer;
    studio.view = 'full';
    studio._isSequenceMounted = () => true;
    studio.sequencePlayer = {
      _gapOverlay: { hidden: false },
      playlist: { segments: [{ kind: 'gap' }] },
      _activeIndex: 0,
      _activeSlot: () => video,
    };
    assert.equal(studio._activeCaptureVideo(), null, 'SequencePlayer on gap must not expose capture video');
    assert.equal(studio._resolveClipGrabTarget(), null, 'SequencePlayer on gap must not resolve clip target');
    studio.syncTransport();
    assert.equal(grabBtn.disabled, true, 'Grab frame disabled on SequencePlayer gap');

    // SequencePlayer with hidden gap overlay still detects gap via playlist.segments
    studio.sequencePlayer = {
      _gapOverlay: { hidden: true },
      playlist: { segments: [{ kind: 'gap' }] },
      _activeIndex: 0,
      _activeSlot: () => video,
    };
    assert.equal(studio._isSequenceOnGap(), true, 'SequencePlayer gap detected via playlist.segments');
    assert.equal(studio._activeCaptureVideo(), null, 'SequencePlayer on playlist gap must not expose capture video');
    assert.equal(studio._resolveClipGrabTarget(), null, 'SequencePlayer on playlist gap must not resolve clip target');

    // SequencePlayer with uninitialized _activeIndex (-1) falls back instead of extracting base clip
    studio.sequencePlayer = {
      _gapOverlay: { hidden: true },
      playlist: { segments: [{ kind: 'box', boxId: 'a' }] },
      _activeIndex: -1,
      _activeSlot: () => video,
    };
    assert.equal(studio._resolveClipGrabTarget(), null, 'SequencePlayer with _activeIndex: -1 must not resolve clip target');

    // SequencePlayer on a join bridge segment falls back to canvas capture instead of extracting base clip
    studio.sequencePlayer = {
      _gapOverlay: { hidden: true },
      playlist: { segments: [{ kind: 'bridge', boxId: 'a' }] },
      _activeIndex: 0,
      _activeSlot: () => video,
    };
    assert.equal(studio._resolveClipGrabTarget(), null, 'SequencePlayer on bridge segment must not resolve base clip target');
    assert.equal(studio._activeCaptureVideo(), video, 'SequencePlayer on bridge segment exposes active video for canvas capture');
    const beforeBridgeExtract = extractedPayloads.length;
    const bridgeSeqRes = await studio.grabCurrentFrame({ mode: 'download' });
    assert.equal(bridgeSeqRes.source, 'canvas', 'SequencePlayer bridge segment grabs via canvas');
    assert.equal(extractedPayloads.length, beforeBridgeExtract, 'SequencePlayer bridge segment must not call extractPatchFrame');

    // SequencePlayer on mismatched box segment falls back to canvas capture; matching box segment resolves clip target
    studio.sequencePlayer = {
      _gapOverlay: { hidden: true },
      playlist: { segments: [{ kind: 'box', boxId: 'b' }] },
      _activeIndex: 0,
      _activeSlot: () => video,
    };
    assert.equal(studio._resolveClipGrabTarget(), null, 'SequencePlayer on mismatched boxId must not resolve base clip target');
    studio.sequencePlayer = {
      _gapOverlay: { hidden: true },
      playlist: { segments: [{ kind: 'box', boxId: 'a' }] },
      _activeIndex: 0,
      _activeSlot: () => video,
    };
    assert.equal(studio._resolveClipGrabTarget()?.box?.id, 'a', 'SequencePlayer on matching box segment resolves clip target');
    studio._isSequenceMounted = origIsSeq;
    studio.sequencePlayer = origSeqPlayer;

    // Freeze-frame clips (box.freeze) fall back to canvas capture instead of calling extractPatchFrame
    editor.state.boxes[0].freeze = { source_take: 'clip_001.mp4', frame: 5 };
    assert.equal(studio._resolveClipGrabTarget(), null, 'freeze-frame clip must not resolve to extractPatchFrame');
    const beforeFreezeExtract = extractedPayloads.length;
    const freezeRes = await studio.grabCurrentFrame({ mode: 'download' });
    assert.equal(freezeRes.source, 'canvas', 'freeze-frame clip falls back to canvas capture');
    assert.equal(extractedPayloads.length, beforeFreezeExtract, 'freeze-frame clip must not call extractPatchFrame');
    delete editor.state.boxes[0].freeze;

    // Composited/stacked previews fall back to canvas capture instead of extracting uncomposited base take
    video.dataset.stacked = '1';
    assert.equal(studio._resolveClipGrabTarget(), null, 'activeVideo with dataset.stacked="1" must fall back to canvas');
    video.dataset.stacked = '';
    const origStatusOf = editor.statusOf;
    editor.statusOf = (box) => (box?.id === 'a' ? { stack: { file: { filename: 'stacked_a.mp4' } } } : null);
    assert.equal(studio._resolveClipGrabTarget(), null, 'clip with statusOf(box).stack.file must fall back to canvas');
    editor.statusOf = origStatusOf;

    // Prototype host.uploadPicture fallback preserves `this` binding in strict ESM
    const origEditorUpload = editor.host.uploadPicture;
    const origEditorImport = editor.host.importGuide;
    const targetHost = studio.host;
    const origHostProto = Object.getPrototypeOf(targetHost);
    let boundThis = null;
    class BoundHostProto {
      async uploadPicture(file) {
        boundThis = this;
        return { filename: `bound_${file.name || 'frame.png'}`, subfolder: 'h3_guides', type: 'input' };
      }
    }
    delete editor.host.uploadPicture;
    delete editor.host.importGuide;
    Object.setPrototypeOf(targetHost, BoundHostProto.prototype);
    try {
      editor.playheadFrame = 60;
      const boundRes = await studio.grabCurrentFrame({ mode: 'stills' });
      assert.equal(boundThis, targetHost, 'host.uploadPicture prototype fallback must preserve `this` binding');
      assert.ok(boundRes?.slot, 'bound host.uploadPicture fallback saves grabbed frame to Slots');
    } finally {
      Object.setPrototypeOf(targetHost, origHostProto);
      editor.host.uploadPicture = origEditorUpload;
      editor.host.importGuide = origEditorImport;
      editor.playheadFrame = 15;
    }

    // ComparePlayer falls back to videoA when videoB readyState < 2
    const origIsCmp = studio._isCompareMounted.bind(studio);
    const origCmpPlayer = studio.comparePlayer;
    const fakeVideoA = { readyState: 4, videoWidth: 640, videoHeight: 360 };
    const fakeVideoB = { readyState: 1, videoWidth: 640, videoHeight: 360 };
    studio.view = 'compare';
    studio._isCompareMounted = () => true;
    studio.comparePlayer = { videoA: fakeVideoA, videoB: fakeVideoB };
    assert.equal(studio._activeCaptureVideo(), fakeVideoA, 'ComparePlayer falls back to videoA when videoB is not ready');
    studio._isCompareMounted = origIsCmp;
    studio.comparePlayer = origCmpPlayer;
    studio.view = 'full';

    // Canvas CORS SecurityError surfaces clear message via assertive announcer and resets busy flag
    canvasSecurityError = true;
    editor.playheadFrame = 60;
    const corsRes = await studio.grabCurrentFrame({ mode: 'download' });
    assert.equal(corsRes, null);
    assert.equal(studio._grabFrameBusy, false, 'busy flag must not stay stuck after CORS error');
    assert.match(studio.statusToastText.textContent, /CORS/i);
    assert.ok(announcements.some((a) => /CORS/i.test(a.text) && a.opts?.politeness === 'assertive'), 'CORS error announced assertively');
    canvasSecurityError = false;

    // 8) In-flight async grab bails cleanly when Studio closes / switches host
    editor.playheadFrame = 15;
    let resolveStale;
    nextExtractDeferred = new Promise((resolve) => { resolveStale = resolve; });
    const picsBeforeStale = editor.state.pictures.length;
    const dlBeforeStale = downloads.length;
    const staleGrab = studio.grabCurrentFrame({ mode: 'stills' });
    assert.equal(studio._grabFrameBusy, true);
    const savedHost = studio.host;
    studio.root.hidden = true;
    studio.host = null;
    resolveStale({ ok: true, file: { filename: 'stale.png', subfolder: 'h3_previews', type: 'output' } });
    const staleResult = await staleGrab;
    assert.equal(staleResult, null, 'in-flight grab must bail cleanly when host changes or Studio hides');
    assert.equal(editor.state.pictures.length, picsBeforeStale, 'stale grab must not mutate state.pictures');
    assert.equal(downloads.length, dlBeforeStale, 'stale grab must not trigger downloads');
    assert.equal(studio._grabFrameBusy, false, 'busy flag resets cleanly on stale bail');
    studio.host = savedHost;
    studio.root.hidden = false;
    studio.syncTransport();

    // 8b) onProjectSwitched on the same host cancels in-flight grab, closes grabFrameMenu, and clears statusToast
    studio.openGrabFrameMenu();
    assert.equal(studio.grabFrameMenu.hidden, false);
    let resolveSwitch;
    nextExtractDeferred = new Promise((resolve) => { resolveSwitch = resolve; });
    const picsBeforeSwitch = editor.state.pictures.length;
    const switchGrab = studio.grabCurrentFrame({ mode: 'slots' });
    assert.equal(studio._grabFrameBusy, true);
    assert.equal(studio.statusToast.hidden, false, 'in-flight Save to Slots shows persistent statusToast');
    assert.match(studio.statusToastText.textContent, /Saving frame to Slots/);
    studio.onProjectSwitched();
    assert.equal(studio.grabFrameMenu.hidden, true, 'onProjectSwitched must close grabFrameMenu');
    assert.equal(studio._grabFrameBusy, false, 'onProjectSwitched resets busy flag');
    assert.equal(studio.statusToast.hidden, true, 'onProjectSwitched must hide in-flight statusToast');
    assert.equal(studio.statusToastText.textContent, '', 'onProjectSwitched clears statusToast text');
    resolveSwitch({ ok: true, file: { filename: 'switched.png', subfolder: 'h3_previews', type: 'output' } });
    const switchResult = await switchGrab;
    assert.equal(switchResult, null, 'in-flight grab must bail cleanly when onProjectSwitched fires on same host');
    assert.equal(editor.state.pictures.length, picsBeforeSwitch, 'cancelled grab after project switch must not mutate new project state.pictures');
    assert.equal(studio.statusToast.hidden, true, 'cancelled grab resolution must not re-show statusToast');

    // 8c) Re-checking editor.readOnly after await prevents writing to state.pictures if timeline becomes read-only mid-grab
    let resolveRo;
    nextExtractDeferred = new Promise((resolve) => { resolveRo = resolve; });
    const picsBeforeRo = editor.state.pictures.length;
    const roGrab = studio.grabCurrentFrame({ mode: 'stills' });
    Object.defineProperty(editor, 'readOnly', { value: ['future-feature'], configurable: true });
    resolveRo({ ok: true, file: { filename: 'became_ro.png', subfolder: 'h3_previews', type: 'output' } });
    const roResult = await roGrab;
    assert.equal(roResult, null, 'grab must abort save when timeline becomes read-only mid-grab');
    assert.equal(editor.state.pictures.length, picsBeforeRo, 'mid-grab read-only transition must not mutate state.pictures');
    delete editor.readOnly;

    // 9) Shift+G keyboard shortcut triggers Download PNG, respecting input-focus and modal guards
    editor.playheadFrame = 15;
    const beforeShortcutExtracts = extractedPayloads.length;
    studio.key(makeKeyEvent('G', studio.root, { shiftKey: true }));
    await new Promise((r) => origSetTimeout(r, 0));
    assert.equal(extractedPayloads.length, beforeShortcutExtracts + 1, 'Shift+G triggers Download PNG');

    // Blocked in text input
    const input = document.createElement('input');
    studio.key(makeKeyEvent('G', input, { shiftKey: true }));
    await new Promise((r) => origSetTimeout(r, 0));
    assert.equal(extractedPayloads.length, beforeShortcutExtracts + 1, 'Shift+G blocked when input is focused');

    // Blocked when modal is open
    studio.openShortcutsDialog();
    studio.key(makeKeyEvent('G', studio.root, { shiftKey: true }));
    await new Promise((r) => origSetTimeout(r, 0));
    assert.equal(extractedPayloads.length, beforeShortcutExtracts + 1, 'Shift+G blocked when shortcuts modal is open');
    studio.closeShortcutsDialog();

    // Respects WCAG 2.1.4 shortcutMode gating (modifier requires Alt+Shift+G; off disables both) and updates tooltips
    studio.setShortcutMode('modifier', { announce: false });
    assert.match(grabBtn.title, /Alt\+Shift\+G to download PNG\)$/, 'modifier shortcutMode updates capture button tooltip to Alt+Shift+G');
    assert.match(studio.grabFrameDownloadItem.title, /\(Alt\+Shift\+G\)$/, 'modifier shortcutMode updates Download PNG tooltip to Alt+Shift+G');
    studio.key(makeKeyEvent('G', studio.root, { shiftKey: true }));
    await new Promise((r) => origSetTimeout(r, 0));
    assert.equal(extractedPayloads.length, beforeShortcutExtracts + 1, 'Shift+G blocked in modifier shortcutMode');
    studio.key(makeKeyEvent('G', studio.root, { altKey: true, shiftKey: true, code: 'KeyG' }));
    await new Promise((r) => origSetTimeout(r, 0));
    assert.equal(extractedPayloads.length, beforeShortcutExtracts + 2, 'Alt+Shift+G triggers Download PNG in modifier shortcutMode');

    studio.setShortcutMode('off', { announce: false });
    assert.equal(grabBtn.title, 'Capture frame, Match Frame, or save to Slots', 'off shortcutMode omits shortcut hint from capture button tooltip');
    assert.equal(studio.grabFrameDownloadItem.title, 'Download the current frame as a PNG file', 'off shortcutMode omits shortcut hint from Download PNG tooltip');
    studio.key(makeKeyEvent('G', studio.root, { shiftKey: true }));
    studio.key(makeKeyEvent('G', studio.root, { altKey: true, shiftKey: true, code: 'KeyG' }));
    await new Promise((r) => origSetTimeout(r, 0));
    assert.equal(extractedPayloads.length, beforeShortcutExtracts + 2, 'Grab Frame shortcut disabled when shortcutMode is off');
    studio.setShortcutMode('single', { announce: false });
    assert.match(grabBtn.title, /Shift\+G to download PNG\)$/, 'single shortcutMode restores Shift+G in capture button tooltip');
    assert.match(studio.grabFrameDownloadItem.title, /\(Shift\+G\)$/, 'single shortcutMode restores Shift+G in Download PNG tooltip');

    // 10) Frame-targeting fixes: Expanded Timeline stale hidden Viewer <video>, trimmed final clip end, and baked full_video bridges
    {
      const savedView = studio.view;
      const savedBoxes = editor.state.boxes;
      const savedBridges = editor.state.bridges;
      const savedVideoClock = editor.videoClock;
      const savedStatus = editor.status;
      const savedIsClipRendered = editor.isClipRendered;
      const savedBridgeStatusOf = editor.bridgeStatusOf;
      const savedVideoBox = video.dataset.box;
      const savedVideoView = video.dataset.view;
      const savedVideoTime = video.currentTime;
      const savedPlayhead = editor.playheadFrame;
      try {
        // 10a) Expanded Timeline: hidden Viewer <video> is never captured, scrubbing to unrendered clip disables Grab Frame,
        // and scrubbing to another rendered clip extracts that clip even if hidden Viewer was on a different clip/view.
        editor.state.boxes = [
          { id: 'a', frames: 48, exact: true },
          { id: 'b', frames: 48, exact: true },
        ];
        editor.state.bridges = [];
        editor.videoClock = null;
        studio.view = 'take';
        studio.showVideo('/view?filename=take_a.mp4', { view: 'take', box: 'a' });
        const expVideo = studio.activeVideo();
        expVideo.readyState = 4;
        expVideo.videoWidth = 640;
        expVideo.videoHeight = 360;
        editor.isClipRendered = (idx) => idx === 0;
        assert.equal(studio._activeCaptureVideo(), expVideo, 'before expanding, Viewer <video> is capturable');
        studio.root.classList.add('h3cx-timeline-expanded');

        // Hidden Viewer <video> must not be returned by _activeCaptureVideo() when Expanded Timeline is active
        assert.equal(studio._activeCaptureVideo(), null, 'Expanded Timeline must not capture hidden Viewer <video>');

        // Scrubbing onto unrendered clip 2 disables Grab Frame instead of capturing stale clip 1 video
        editor.playheadFrame = 60;
        studio.syncTransport();
        assert.equal(studio._resolveClipGrabTarget(), null, 'Expanded Timeline on unrendered clip has no clip grab target');
        assert.equal(studio._canGrabFrame(), false, 'Expanded Timeline on unrendered clip disables Grab Frame');
        assert.equal(grabBtn.disabled, true, 'Grab Frame button disabled on unrendered clip in Expanded Timeline');
        const unrenderedRes = await studio.grabCurrentFrame({ mode: 'download' });
        assert.equal(unrenderedRes, null, 'Expanded Timeline on unrendered clip must not grab stale hidden video');

        // Scrubbing onto rendered clip 2 while hidden Viewer was still on clip 1 / compare view extracts clip 2
        editor.isClipRendered = () => true;
        studio.view = 'compare';
        editor.playheadFrame = 60;
        studio.syncTransport();
        assert.equal(studio._canGrabFrame(), true, 'Expanded Timeline on rendered clip 2 enables Grab Frame');
        const expTarget = studio._resolveClipGrabTarget();
        assert.equal(expTarget?.box?.id, 'b', 'Expanded Timeline resolves scrubbed clip 2 regardless of hidden Viewer clip/view');
        assert.equal(expTarget?.frame, 12, 'Expanded Timeline resolves exact clip-local frame on clip 2');
        const beforeExpExtracts = extractedPayloads.length;
        const expRes = await studio.grabCurrentFrame({ mode: 'download' });
        assert.ok(expRes?.filename, 'Expanded Timeline extracts rendered clip 2 via extractPatchFrame');
        assert.equal(extractedPayloads.length, beforeExpExtracts + 1);
        assert.equal(extractedPayloads.at(-1).box, 'b');
        assert.equal(extractedPayloads.at(-1).frame, 12);

        studio.root.classList.remove('h3cx-timeline-expanded');

        // 10b) Trimmed final clip end (globalFrame === last.end) clamps to trim_out - 1 instead of trimmed-out frame trim_out
        editor.state.boxes = [
          { id: 'a', frames: 48, exact: true },
          { id: 'b', frames: 48, exact: true, trim_in: 4, trim_out: 20 },
        ];
        studio.view = 'full';
        studio.showVideo('/view?filename=full.mp4', { view: 'full' });
        const fullVideo = studio.activeVideo();
        fullVideo.readyState = 4;
        fullVideo.videoWidth = 640;
        fullVideo.videoHeight = 360;
        // Clip 1 visible = 48 ([0, 48)), Clip 2 visible = 20 - 4 = 16 ([48, 64)), so last.end = 64
        editor.playheadFrame = 64;
        const trimmedEndTarget = studio._resolveClipGrabTarget();
        assert.equal(trimmedEndTarget?.box?.id, 'b', 'last.end resolves final trimmed clip');
        assert.equal(trimmedEndTarget?.frame, 19, 'last.end clamps to trim_out - 1 (19) instead of trimmed-out frame 20');

        // 10c) Baked full_video MP4 paused during an insert bridge (moves === 0) falls back to canvas capture
        editor.state.boxes = [
          { id: 'a', frames: 48, exact: true },
          { id: 'b', frames: 48, exact: true },
        ];
        editor.state.bridges = [{ before: 'b', mode: 'insert', frames: 24 }];
        editor.videoClock = [
          [0, 48, 0, 1],
          [48, 24, 48, 0],
          [72, 48, 48, 1],
        ];
        fullVideo.currentTime = 56 / 24; // inside insert bridge [48, 72)
        editor.playheadFrame = 48; // timeline holds at clip 2 start during insert bridge
        assert.equal(studio._resolveClipGrabTarget(), null, 'baked full_video paused inside insert bridge (moves === 0) must not extract next clip base frame');
        const beforeInsertExtracts = extractedPayloads.length;
        const insertRes = await studio.grabCurrentFrame({ mode: 'download' });
        assert.equal(insertRes?.source, 'canvas', 'baked full_video paused in insert bridge falls back to canvas capture');
        assert.equal(extractedPayloads.length, beforeInsertExtracts, 'insert bridge grab must not call extractPatchFrame');

        // Once video advances past the insert bridge into clip 2, clip extraction resumes
        fullVideo.currentTime = 74 / 24; // video frame 74 -> clip 2 frame 2
        editor.playheadFrame = 50;
        const afterInsertTarget = studio._resolveClipGrabTarget();
        assert.equal(afterInsertTarget?.box?.id, 'b', 'baked full_video past insert bridge resolves clip 2');
        assert.equal(afterInsertTarget?.frame, 2, 'baked full_video past insert bridge resolves clip 2 frame 2');

        // 10d) Baked full_video MP4 paused during an active edit bridge overlap window falls back to canvas capture
        editor.videoClock = null;
        editor.state.bridges = [{ before: 'b', mode: 'edit', left: 8, right: 8 }];
        editor.status = {
          ...(savedStatus || {}),
          bridges: [{ box: 'b', status: 'done', video: { filename: 'edit_bridge_b.mp4' } }],
        };
        editor.bridgeStatusOf = (id) => editor.status.bridges.find((entry) => entry.box === id) ?? null;

        // Overlap window is [48 - 8, 48 + 8) = [40, 56)
        editor.playheadFrame = 44;
        fullVideo.currentTime = 44 / 24;
        assert.equal(studio._resolveClipGrabTarget(), null, 'baked full_video inside edit bridge left overlap falls back to canvas');
        editor.playheadFrame = 50;
        fullVideo.currentTime = 50 / 24;
        assert.equal(studio._resolveClipGrabTarget(), null, 'baked full_video inside edit bridge right overlap falls back to canvas');
        const beforeEditExtracts = extractedPayloads.length;
        const editBridgeRes = await studio.grabCurrentFrame({ mode: 'download' });
        assert.equal(editBridgeRes?.source, 'canvas', 'baked full_video paused in edit bridge falls back to canvas capture');
        assert.equal(extractedPayloads.length, beforeEditExtracts, 'edit bridge grab must not call extractPatchFrame');

        // Outside edit bridge window, clip extraction works normally
        editor.playheadFrame = 39;
        fullVideo.currentTime = 39 / 24;
        assert.equal(studio._resolveClipGrabTarget()?.box?.id, 'a');
        assert.equal(studio._resolveClipGrabTarget()?.frame, 39);
        editor.playheadFrame = 56;
        fullVideo.currentTime = 56 / 24;
        assert.equal(studio._resolveClipGrabTarget()?.box?.id, 'b');
        assert.equal(studio._resolveClipGrabTarget()?.frame, 8);

        // Pending or bypassed edit bridge does not block clip extraction
        editor.state.bridges = [{ before: 'b', mode: 'edit', left: 8, right: 8, bypass: true }];
        editor.playheadFrame = 50;
        assert.equal(studio._resolveClipGrabTarget()?.box?.id, 'b', 'bypassed edit bridge does not block clip extraction');
        editor.state.bridges = [{ before: 'b', mode: 'edit', left: 8, right: 8 }];
        editor.status.bridges = [{ box: 'b', status: 'pending', video: null }];
        assert.equal(studio._resolveClipGrabTarget()?.box?.id, 'b', 'unrendered edit bridge does not block clip extraction');
      } finally {
        studio.root.classList.remove('h3cx-timeline-expanded');
        studio.view = savedView;
        editor.state.boxes = savedBoxes;
        editor.state.bridges = savedBridges;
        editor.videoClock = savedVideoClock;
        editor.status = savedStatus;
        editor.isClipRendered = savedIsClipRendered;
        editor.bridgeStatusOf = savedBridgeStatusOf;
        video.dataset.box = savedVideoBox;
        video.dataset.view = savedVideoView;
        video.currentTime = savedVideoTime;
        editor.playheadFrame = savedPlayhead;
      }
    }
  } finally {
    globalThis.setTimeout = origSetTimeout;
    document.createElement = origCreateElement;
    URL.createObjectURL = origCreateObjectURL;
    URL.revokeObjectURL = origRevokeObjectURL;
    studio.giveBack();
    editor.destroy();
  }
});

test('Inline marker editor popover (save, color, notes, delete, Escape, promptFn fallback) and Shift+M / Alt+M marker jump shortcuts', async () => {
  const { STUDIO_SHORTCUTS } = await import('../../web/h3c_studio.mjs');
  const editingGroup = STUDIO_SHORTCUTS.find((g) => g.category === 'Editing and Marking');
  assert.ok(editingGroup, 'Editing and Marking shortcut group must exist');
  assert.ok(editingGroup.items.some((it) => it.keys.join('+') === 'Shift+M'), 'STUDIO_SHORTCUTS must list Shift+M');
  assert.ok(editingGroup.items.some((it) => it.keys.join('+') === 'Alt+M'), 'STUDIO_SHORTCUTS must list Alt+M');

  const doc = {
    version: 1,
    boxes: [
      { id: 'a', frames: 96, cut: true, prompt: 'First.', seed: 1 },
      { id: 'b', frames: 96, cut: true, prompt: 'Second.', seed: 2 },
    ],
  };
  const { editor, studio } = await makeStudioHarness(doc);
  const prevPrompt = globalThis.prompt;
  let globalPromptCalls = 0;
  globalThis.prompt = () => { globalPromptCalls += 1; return 'SHOULD NOT BE CALLED'; };
  try {
    document.activeElement = studio.root;
    editor.setPlayhead(48);

    // 1) Pressing M once drops a marker without stealing focus; pressing M again opens the inline popover without calling globalThis.prompt
    studio.key(makeKeyEvent('m', studio.root));
    assert.equal(globalPromptCalls, 0, 'globalThis.prompt must never be called');
    assert.equal(editor.state.markers.length, 1);
    assert.equal(editor.markerPopover, null, 'first M press drops marker without stealing focus');

    studio.key(makeKeyEvent('m', studio.root));
    assert.equal(globalPromptCalls, 0, 'globalThis.prompt must never be called on edit');
    assert.ok(editor.markerPopover, 'second M press on existing marker opens inline marker popover');
    assert.equal(editor.markerPopover.el.dataset.markerId, editor.state.markers[0].id);

    // 2) Edit label, pick Red swatch, add notes, click Save
    editor.markerPopover.labelInput.value = 'VFX Beat';
    const redSwatch = editor.markerPopover.swatches.find((s) => s.dataset.color === '#E0605A');
    assert.ok(redSwatch, 'Red color preset swatch must exist');
    redSwatch.click();
    assert.equal(redSwatch.getAttribute('aria-pressed'), 'true');
    editor.markerPopover.notesInput.value = 'Check sparks continuity';
    editor.markerPopover.saveBtn.click();

    assert.equal(editor.markerPopover, null, 'Save closes inline marker popover');
    assert.equal(editor.state.markers[0].label, 'VFX Beat');
    assert.equal(editor.state.markers[0].color, '#E0605A');
    assert.equal(editor.state.markers[0].notes, 'Check sparks continuity');

    // Tooltip on ruler pin includes notes
    const pin = findAll(editor.rulerEl, (n) => n.classList?.contains?.('h3ct-marker'))[0];
    assert.ok(pin, 'ruler marker pin rendered');
    assert.match(pin.title, /VFX Beat/);
    assert.match(pin.title, /Check sparks continuity/);

    // 3) Double-click pin reopens popover; Escape via Studio.key() dismisses it without closing Studio
    pin.dispatchEvent({ type: 'dblclick', preventDefault() {}, stopPropagation() {} });
    assert.ok(editor.markerPopover, 'double-clicking pin opens inline marker popover');
    studio.key(makeKeyEvent('Escape', editor.markerPopover.labelInput));
    assert.equal(editor.markerPopover, null, 'Escape dismisses inline marker popover');
    assert.equal(studio.root.hidden, false, 'Escape on marker popover must not close Studio');

    // 4) Explicit promptFn parameter still works as headless fallback
    editor.addOrEditMarkerAt(48, { promptFn: () => 'Prompt Fallback' });
    assert.equal(editor.state.markers[0].label, 'Prompt Fallback');
    assert.equal(editor.markerPopover, null, 'promptFn fallback does not open popover');

    // 5) Popover Delete button removes the marker
    editor.addOrEditMarkerAt(48);
    assert.ok(editor.markerPopover);
    editor.markerPopover.deleteBtn.click();
    assert.equal(editor.markerPopover, null, 'Delete closes popover');
    assert.equal(editor.state.markers, undefined, 'Delete removes marker');

    // 6) Shift+M (previous marker) and Alt+M / macOS Option+M (KeyM) (next marker) navigation
    editor.addOrEditMarkerAt(24, { label: 'M1' });
    editor.addOrEditMarkerAt(72, { label: 'M2' });
    editor.addOrEditMarkerAt(140, { label: 'M3' });

    const seekCalls = [];
    const origSeek = studio.seekTimeline.bind(studio);
    studio.seekTimeline = (frame, opts) => {
      seekCalls.push(frame);
      editor.setPlayhead(frame);
      return origSeek(frame, opts);
    };

    editor.setPlayhead(0);
    // Alt+M with macOS Option+M character ('µ') and code 'KeyM'
    studio.key(makeKeyEvent('µ', studio.root, { altKey: true, code: 'KeyM' }));
    assert.equal(seekCalls.at(-1), 24, 'Alt+M (KeyM) jumps to first marker after 0');

    studio.key(makeKeyEvent('m', studio.root, { altKey: true, code: 'KeyM' }));
    assert.equal(seekCalls.at(-1), 72, 'Alt+M jumps to next marker (72)');

    studio.key(makeKeyEvent('m', studio.root, { altKey: true, code: 'KeyM' }));
    assert.equal(seekCalls.at(-1), 140, 'Alt+M jumps to last marker (140)');

    const countAtEnd = seekCalls.length;
    studio.key(makeKeyEvent('m', studio.root, { altKey: true, code: 'KeyM' }));
    assert.equal(seekCalls.length, countAtEnd, 'Alt+M at last marker is a no-op');

    studio.key(makeKeyEvent('M', studio.root, { shiftKey: true, code: 'KeyM' }));
    assert.equal(seekCalls.at(-1), 72, 'Shift+M jumps to previous marker (72)');

    studio.key(makeKeyEvent('M', studio.root, { shiftKey: true, code: 'KeyM' }));
    assert.equal(seekCalls.at(-1), 24, 'Shift+M jumps to first marker (24)');

    const countAtStart = seekCalls.length;
    studio.key(makeKeyEvent('M', studio.root, { shiftKey: true, code: 'KeyM' }));
    assert.equal(seekCalls.length, countAtStart, 'Shift+M at first marker is a no-op');

    // 6b) WCAG 2.1.4: Shift+M is gated through shortcutMode (active in 'single', suppressed in 'off' & 'modifier', and never misfires on AZERTY '?')
    editor.setPlayhead(140);
    // In 'single' mode, AZERTY '?' (code KeyM + shiftKey) opens shortcuts dialog and does NOT jump to previous marker
    const countBeforeAzerty = seekCalls.length;
    studio.key(makeKeyEvent('?', studio.root, { shiftKey: true, code: 'KeyM' }));
    assert.equal(seekCalls.length, countBeforeAzerty, 'AZERTY ? (code KeyM) in single mode must not jump to previous marker');
    assert.equal(studio.shortcutsDialog.open, true, 'AZERTY ? opens shortcuts dialog in single mode');
    studio.key(makeKeyEvent('Escape', studio.shortcutsDialog));
    assert.equal(studio.shortcutsDialog.open, false);

    // In 'off' mode: Shift+M and AZERTY ? are suppressed, Alt+M stays active, and dialog shows Off badge for Shift+M
    studio.setShortcutMode('off', { announce: false });
    const prevMarkerRowsOff = findAll(studio._shortcutsGrid, (n) => n.classList?.contains?.('h3cx-shortcuts-row'))
      .find((r) => /Jump to previous marker/i.test(r.textContent));
    assert.ok(prevMarkerRowsOff?.classList?.contains('is-disabled'), 'Shift+M row is marked disabled in Off mode');
    assert.equal(findAll(prevMarkerRowsOff, (n) => n.tagName === 'KBD').length, 0, 'Shift+M row shows Off badge without <kbd> in Off mode');
    const shiftMOff = makeKeyEvent('M', studio.root, { shiftKey: true, code: 'KeyM' });
    studio.key(shiftMOff);
    assert.equal(shiftMOff.defaultPrevented, false, 'Shift+M must be suppressed in Off mode');
    assert.equal(editor.playheadFrame, 140);
    const azertyOff = makeKeyEvent('?', studio.root, { shiftKey: true, code: 'KeyM' });
    studio.key(azertyOff);
    assert.equal(azertyOff.defaultPrevented, false, 'AZERTY ? (code KeyM) must be suppressed in Off mode');
    assert.equal(editor.playheadFrame, 140);
    editor.setPlayhead(0);
    const altMOff = makeKeyEvent('m', studio.root, { altKey: true, code: 'KeyM' });
    studio.key(altMOff);
    assert.equal(altMOff.defaultPrevented, true, 'Alt+M stays active in Off mode');
    assert.equal(seekCalls.at(-1), 24);

    // In 'modifier' mode: Shift+M is suppressed, prevMarker remaps to Alt+Shift+P without colliding with Alt+Shift+M, while Alt+M stays active
    studio.setShortcutMode('modifier', { announce: false });
    const prevMarkerRowMod = findAll(studio._shortcutsGrid, (n) => n.classList?.contains?.('h3cx-shortcuts-row'))
      .find((r) => /Jump to previous marker/i.test(r.textContent));
    assert.equal(prevMarkerRowMod?.classList?.contains('is-disabled'), false, 'prevMarker row is enabled in Require Alt+Shift mode');
    assert.deepEqual(
      findAll(prevMarkerRowMod, (n) => n.tagName === 'KBD').map((n) => n.textContent),
      ['Alt', 'Shift', 'P'],
      'prevMarker row displays Alt+Shift+P in Require Alt+Shift mode',
    );
    editor.setPlayhead(140);
    const shiftMMod = makeKeyEvent('M', studio.root, { shiftKey: true, code: 'KeyM' });
    studio.key(shiftMMod);
    assert.equal(shiftMMod.defaultPrevented, false, 'Shift+M must be suppressed in Require Alt+Shift mode');
    assert.equal(editor.playheadFrame, 140);

    const altShiftPMod = makeKeyEvent('P', studio.root, { altKey: true, shiftKey: true, code: 'KeyP' });
    studio.key(altShiftPMod);
    assert.equal(altShiftPMod.defaultPrevented, true, 'Alt+Shift+P jumps to previous marker in Require Alt+Shift mode');
    assert.equal(seekCalls.at(-1), 72, 'Alt+Shift+P jumped from 140 to previous marker at 72');

    // Alt+Shift+M still adds/edits marker at playhead and does not jump backward
    const markersBeforeAltShiftM = editor.state.markers.length;
    editor.setPlayhead(100);
    const altShiftMMod = makeKeyEvent('M', studio.root, { altKey: true, shiftKey: true, code: 'KeyM' });
    studio.key(altShiftMMod);
    assert.equal(altShiftMMod.defaultPrevented, true, 'Alt+Shift+M still invokes Add marker in Require Alt+Shift mode');
    assert.equal(editor.state.markers.length, markersBeforeAltShiftM + 1, 'Alt+Shift+M adds a marker without colliding with prevMarker');
    editor.state.markers.pop();
    editor.setPlayhead(140);

    // In 'off' mode: Alt+Shift+P is also suppressed
    studio.setShortcutMode('off', { announce: false });
    const altShiftPOff = makeKeyEvent('P', studio.root, { altKey: true, shiftKey: true, code: 'KeyP' });
    studio.key(altShiftPOff);
    assert.equal(altShiftPOff.defaultPrevented, false, 'Alt+Shift+P must be suppressed in Off mode');
    assert.equal(editor.playheadFrame, 140);

    // Restore 'single' mode for remaining assertions
    studio.setShortcutMode('single', { announce: false });

    // 7) Regression: Studio.key() blocks timeline shortcuts (Delete/Backspace/J/K/L/M/Arrows) while non-input controls inside markerPopover are focused
    editor.setPlayhead(24);
    editor.pick(editor.state.boxes[0].id);
    const boxesBefore = editor.state.boxes.length;
    editor.addOrEditMarkerAt(24);
    assert.ok(editor.markerPopover, 'popover open on existing marker');
    const swatchEl = editor.markerPopover.swatches[0];
    document.activeElement = swatchEl;
    studio.key(makeKeyEvent('Delete', swatchEl));
    studio.key(makeKeyEvent('Backspace', swatchEl));
    assert.equal(editor.state.boxes.length, boxesBefore, 'Delete/Backspace on popover swatch must not delete selected clip');
    studio.key(makeKeyEvent('ArrowRight', swatchEl));
    studio.key(makeKeyEvent('m', swatchEl));
    assert.equal(editor.playheadFrame, 24, 'ArrowRight/M while popover is open must not move playhead');
    assert.equal(editor.state.markers.length, 3, 'M while popover is open must not drop a new marker');
    editor.closeMarkerPopover({ restoreFocus: false });

    // 8) Regression: Double-clicking a marker pin opens that exact marker even when two markers are <= 2 frames apart
    editor.state.markers.push({ id: 'close_a', frame: 100, label: 'Close A', color: '#4EA1F3' });
    editor.state.markers.push({ id: 'close_b', frame: 101, label: 'Close B', color: '#E0605A' });
    editor.renderRuler();
    const closeBPin = findAll(editor.rulerEl, (n) => n.dataset?.markerId === 'close_b')[0];
    assert.ok(closeBPin, 'pin for close_b rendered');
    closeBPin.dispatchEvent({ type: 'dblclick', preventDefault() {}, stopPropagation() {} });
    assert.equal(editor.markerPopover?.markerId, 'close_b', 'dblclick on close_b pin must open close_b, not close_a');
    editor.closeMarkerPopover({ restoreFocus: false });

    // 9) Regression: Focus restoration on Delete and non-focusable anchors restores to previousActiveEl / focusable container (never drops to body)
    let studioRootFocused = 0;
    const origStudioFocus = studio.root.focus?.bind(studio.root);
    studio.root.tabIndex = -1;
    studio.root.focus = () => {
      studioRootFocused += 1;
      document.activeElement = studio.root;
      origStudioFocus?.();
    };
    document.activeElement = studio.root;
    editor.openMarkerPopover('close_b', { anchorEl: editor.rulerEl }); // rulerEl is a non-focusable div
    assert.ok(editor.markerPopover);
    studioRootFocused = 0;
    editor.markerPopover.deleteBtn.click();
    assert.equal(editor.markerPopover, null);
    assert.ok(studioRootFocused > 0, 'Delete must restore focus to previous focusable element instead of dropping to body');

    // Escape when anchored to non-focusable rulerEl also restores focus to live pin (focusable button) or previousActiveEl
    document.activeElement = studio.root;
    editor.openMarkerPopover('close_a', { anchorEl: editor.rulerEl });
    const closeAPin = findAll(editor.rulerEl, (n) => n.dataset?.markerId === 'close_a')[0];
    let pinFocused = 0;
    closeAPin.focus = () => { pinFocused += 1; document.activeElement = closeAPin; };
    studio.key(makeKeyEvent('Escape', editor.markerPopover.labelInput));
    assert.equal(editor.markerPopover, null);
    assert.equal(pinFocused, 1, 'Escape must restore focus to live focusable pin when marker still exists');

    // 10) Regression: Popover closes cleanly on ExpandedTimeline.setActive() toggle and Studio.giveBack()
    editor.openMarkerPopover('close_a');
    assert.ok(editor.markerPopover);
    if (editor.expandedTimeline) {
      editor.expandedTimeline.setActive(true, { render: false });
      assert.equal(editor.markerPopover, null, 'ExpandedTimeline.setActive(true) must close open marker popover');
      editor.openMarkerPopover('close_a');
      assert.ok(editor.markerPopover);
      editor.expandedTimeline.setActive(false, { render: false });
      assert.equal(editor.markerPopover, null, 'ExpandedTimeline.setActive(false) must close open marker popover');
    }
    editor.openMarkerPopover('close_a');
    assert.ok(editor.markerPopover);
    studio.giveBack();
    assert.equal(editor.markerPopover, null, 'Studio.giveBack() must close open marker popover');

    // 11) Regression: Standalone positioning accounts for container.scrollLeft / container.scrollTop
    editor.root.scrollLeft = 40;
    editor.root.scrollTop = 120;
    editor.root.getBoundingClientRect = () => ({ left: 0, top: 0, width: 600, height: 400, right: 600, bottom: 400 });
    const mockAnchor = {
      isConnected: true,
      getBoundingClientRect: () => ({ left: 200, top: 50, width: 12, height: 16, right: 212, bottom: 66 }),
    };
    const popState = editor.openMarkerPopover('close_a', { anchorEl: mockAnchor });
    assert.ok(popState);
    assert.equal(popState.el.style.top, '192px', 'top must include container.scrollTop (66 + 120 + 6 = 192)');
    assert.equal(popState.el.style.left, '114px', 'left must include container.scrollLeft (200 + 40 + 6 - 132 = 114)');
    editor.closeMarkerPopover({ restoreFocus: false });
  } finally {
    globalThis.prompt = prevPrompt;
    studio.giveBack();
    editor.destroy();
  }
});

test('Targeted shortcut sync updates transport & marker tooltips on startup and mode switch, and Alt+X guards Shift/repeat/non-QWERTY', async () => {
  const { SHORTCUTS_PREFS_KEY } = await import('../../web/h3c_shortcuts.mjs');
  const origLocalStorageDesc = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  const store = new Map([[SHORTCUTS_PREFS_KEY, JSON.stringify({ mode: 'modifier' })]]);
  Object.defineProperty(globalThis, 'localStorage', {
    configurable: true,
    value: {
      getItem: (k) => (store.has(k) ? store.get(k) : null),
      setItem: (k, v) => store.set(k, String(v)),
      removeItem: (k) => store.delete(k),
    },
  });

  const doc = {
    version: 1,
    boxes: [{ id: 'a', frames: 96, cut: true, prompt: 'First.', seed: 1 }],
  };
  let editor;
  let studio;
  try {
    ({ editor, studio } = await makeStudioHarness(doc));

    const assertButtonLabel = (btn, expected, context) => {
      assert.equal(btn.title, expected, `${context}: title`);
      assert.equal(btn.getAttribute('aria-label'), expected, `${context}: aria-label`);
      const sr = [...btn.children].find((n) => n.classList?.contains?.('h3ci-sr') || n.classList?.contains?.('h3ci-caption'));
      assert.equal(sr?.textContent, expected, `${context}: .h3ci-sr caption`);
    };

    // 1) Startup in persisted 'modifier' mode immediately reflects (Alt+Shift+...) hints
    assertButtonLabel(studio.transport.revButton, 'Rewind (Alt+Shift+J)', 'startup modifier revButton');
    assertButtonLabel(studio.transport.fwdButton, 'Fast forward (Alt+Shift+L)', 'startup modifier fwdButton');
    assertButtonLabel(studio.transport.inButton, 'Mark In at playhead (Alt+Shift+I)', 'startup modifier inButton');
    assertButtonLabel(studio.transport.outButton, 'Mark Out at playhead (Alt+Shift+O)', 'startup modifier outButton');
    assertButtonLabel(studio.transport.splitButton, 'Split clip at playhead (Alt+Shift+S)', 'startup modifier splitButton');
    assertButtonLabel(studio.markerButton, 'Add marker (Alt+Shift+M)', 'startup modifier markerButton');

    // Non-character hints stay unchanged
    assert.equal(studio.transport.playButton.title, 'Play (Space)');
    assert.equal(studio.transport.stepBackButton.title, 'Previous frame (, or ← · < or Shift+← −17f)');
    assert.equal(studio.transport.stepFwdButton.title, 'Next frame (. or → · > or Shift+→ +17f)');
    assert.equal(studio.transport.clearRangeButton.title, 'Clear marked range (Alt+X)');

    // 2) Switching to 'off' mode omits shortcut suffixes
    studio.setShortcutMode('off', { announce: false });
    assertButtonLabel(studio.transport.revButton, 'Rewind', 'off revButton');
    assertButtonLabel(studio.transport.fwdButton, 'Fast forward', 'off fwdButton');
    assertButtonLabel(studio.transport.inButton, 'Mark In at playhead', 'off inButton');
    assertButtonLabel(studio.transport.outButton, 'Mark Out at playhead', 'off outButton');
    assertButtonLabel(studio.transport.splitButton, 'Split clip at playhead', 'off splitButton');
    assertButtonLabel(studio.markerButton, 'Add marker', 'off markerButton');
    assert.equal(studio.transport.playButton.title, 'Play (Space)');
    assert.equal(studio.transport.clearRangeButton.title, 'Clear marked range (Alt+X)');

    // 3) Switching back to 'single' mode restores single-key hints
    studio.setShortcutMode('single', { announce: false });
    assertButtonLabel(studio.transport.revButton, 'Rewind (J)', 'single revButton');
    assertButtonLabel(studio.transport.fwdButton, 'Fast forward (L)', 'single fwdButton');
    assertButtonLabel(studio.transport.inButton, 'Mark In at playhead (I)', 'single inButton');
    assertButtonLabel(studio.transport.outButton, 'Mark Out at playhead (O)', 'single outButton');
    assertButtonLabel(studio.transport.splitButton, 'Split clip at playhead (S)', 'single splitButton');
    assertButtonLabel(studio.markerButton, 'Add marker (M)', 'single markerButton');

    // 4) Alt+X handler rejects Alt+Shift+X, repeat, and Dvorak Alt+Q (code KeyX), while accepting Alt+X and macOS Option+X
    editor.setRangeIn(12);
    editor.setRangeOut(60);
    assert.deepEqual(editor.activeRange(), { inFrame: 12, outFrame: 60 });

    const altShiftX = makeKeyEvent('X', studio.root, { altKey: true, shiftKey: true, code: 'KeyX' });
    studio.key(altShiftX);
    assert.equal(altShiftX.defaultPrevented, false, 'Alt+Shift+X must not clear marked range');
    assert.deepEqual(editor.activeRange(), { inFrame: 12, outFrame: 60 });

    const repeatAltX = makeKeyEvent('x', studio.root, { altKey: true, repeat: true, code: 'KeyX' });
    studio.key(repeatAltX);
    assert.equal(repeatAltX.defaultPrevented, false, 'repeated Alt+X must not clear marked range');
    assert.deepEqual(editor.activeRange(), { inFrame: 12, outFrame: 60 });

    const dvorakAltQ = makeKeyEvent('q', studio.root, { altKey: true, code: 'KeyX' });
    studio.key(dvorakAltQ);
    assert.equal(dvorakAltQ.defaultPrevented, false, 'Dvorak Alt+Q (code KeyX) must not clear marked range');
    assert.deepEqual(editor.activeRange(), { inFrame: 12, outFrame: 60 });

    const macOptionX = makeKeyEvent('≈', studio.root, { altKey: true, code: 'KeyX' });
    studio.key(macOptionX);
    assert.equal(macOptionX.defaultPrevented, true, 'macOS Option+X (code KeyX, non-ASCII key) clears marked range');
    assert.equal(editor.activeRange(), null);

    editor.setRangeIn(12);
    editor.setRangeOut(60);
    const dvorakAltX = makeKeyEvent('x', studio.root, { altKey: true, code: 'KeyB' });
    studio.key(dvorakAltX);
    assert.equal(dvorakAltX.defaultPrevented, true, 'Dvorak Alt+X (key x, code KeyB) clears marked range');
    assert.equal(editor.activeRange(), null);
  } finally {
    studio?.giveBack?.();
    editor?.destroy?.();
    if (origLocalStorageDesc) Object.defineProperty(globalThis, 'localStorage', origLocalStorageDesc);
    else delete globalThis.localStorage;
  }
});

test('parseTimecodeInput parses HH:MM:SS:FF, HH:MM:SS.FF, MM:SS:FF, MM:SS.FF, MM:SS, SS.ms, raw frames, relative offsets, clamps bounds, and rejects invalid input', async () => {
  const { parseTimecodeInput } = await import('../../web/h3c_transport.mjs');

  // Absolute timecodes (24fps) — colon and dot frame separators
  assert.equal(parseTimecodeInput('01:02:03:12', { fps: 24, maxFrame: 100000 }), (3600 + 120 + 3) * 24 + 12);
  assert.equal(parseTimecodeInput('01:02:03.12', { fps: 24, maxFrame: 100000 }), (3600 + 120 + 3) * 24 + 12);
  assert.equal(parseTimecodeInput('00:02:12', { fps: 24, maxFrame: 1000 }), 60);
  assert.equal(parseTimecodeInput('00:02.12', { fps: 24, maxFrame: 1000 }), 60);
  assert.equal(parseTimecodeInput('00:00.00', { fps: 24, maxFrame: 1000 }), 0);
  assert.equal(parseTimecodeInput('00:59.23', { fps: 24, maxFrame: 5000 }), 59 * 24 + 23);
  assert.equal(parseTimecodeInput('01:30', { fps: 24, maxFrame: 5000 }), 90 * 24);

  // Seconds (SS.ms / SSs)
  assert.equal(parseTimecodeInput('2.5', { fps: 24, maxFrame: 1000 }), 60);
  assert.equal(parseTimecodeInput('.5', { fps: 24, maxFrame: 1000 }), 12);
  assert.equal(parseTimecodeInput('2.5s', { fps: 24, maxFrame: 1000 }), 60);
  assert.equal(parseTimecodeInput('3s', { fps: 24, maxFrame: 1000 }), 72);

  // Raw frame indices
  assert.equal(parseTimecodeInput('f120', { fps: 24, maxFrame: 1000 }), 120);
  assert.equal(parseTimecodeInput('F48', { fps: 24, maxFrame: 1000 }), 48);
  assert.equal(parseTimecodeInput('120', { fps: 24, maxFrame: 1000 }), 120);
  assert.equal(parseTimecodeInput('120f', { fps: 24, maxFrame: 1000 }), 120);

  // Relative offsets
  assert.equal(parseTimecodeInput('+17', { currentFrame: 48, fps: 24, maxFrame: 1000 }), 65);
  assert.equal(parseTimecodeInput('-24', { currentFrame: 48, fps: 24, maxFrame: 1000 }), 24);
  assert.equal(parseTimecodeInput('+f17', { currentFrame: 10, fps: 24, maxFrame: 1000 }), 27);
  assert.equal(parseTimecodeInput('-10f', { currentFrame: 30, fps: 24, maxFrame: 1000 }), 20);
  assert.equal(parseTimecodeInput('+2s', { currentFrame: 48, fps: 24, maxFrame: 1000 }), 96);
  assert.equal(parseTimecodeInput('-1.5s', { currentFrame: 48, fps: 24, maxFrame: 1000 }), 12);

  // Clamping to [0, maxFrame] and empty timeline (maxFrame = 0)
  assert.equal(parseTimecodeInput('-100', { currentFrame: 48, fps: 24, maxFrame: 123 }), 0);
  assert.equal(parseTimecodeInput('9999', { currentFrame: 0, fps: 24, maxFrame: 123 }), 123);
  assert.equal(parseTimecodeInput('+500', { currentFrame: 100, fps: 24, maxFrame: 123 }), 123);
  assert.equal(parseTimecodeInput('48', { currentFrame: 0, fps: 24, maxFrame: 0 }), 0);

  // Invalid / empty inputs return null
  for (const bad of [
    '', '   ', null, undefined, 'abc', '+', '-', '--5', '+-2',
    '00:75:00', '00:01:24', '00:60:00:00', '1:2:3:4:5', 'f-10', '2.5.1',
    '00:01.24', '00:01.1.2', '00:60.00', '01:60:00.00', '01:02:60.00',
    '01:02:03.24', '01:02:03:04.05', '00:01.', '00.01:02', ':01.02',
  ]) {
    assert.equal(parseTimecodeInput(bad, { currentFrame: 48, fps: 24, maxFrame: 1000 }), null, `expected null for ${JSON.stringify(bad)}`);
  }
});

test('Inline timecode jump: click-to-edit, Shift+T and = shortcuts across modes, playback update preservation, sequence player seek, Escape/blur cancel', async () => {
  const { STUDIO_SHORTCUTS, CHARACTER_SHORTCUTS } = await import('../../web/h3c_shortcuts.mjs');
  assert.ok(CHARACTER_SHORTCUTS.jumpTimecode, 'CHARACTER_SHORTCUTS registers jumpTimecode');
  const navCategory = STUDIO_SHORTCUTS.find((c) => c.category === 'Navigation and 17-Frame Stepping');
  assert.ok(navCategory?.items.some((item) => item.action === 'jumpTimecode' && item.keys.join('+') === 'Shift+T'),
    'STUDIO_SHORTCUTS documents Shift+T under Navigation and 17-Frame Stepping');

  const doc = {
    version: 1,
    boxes: [
      { id: 'a', frames: 72, exact: true, cut: true, prompt: 'Clip A.', seed: 1 },
      { id: 'b', frames: 72, exact: true, cut: true, prompt: 'Clip B.', seed: 2 },
    ],
  };
  const { studio, editor } = await makeStudioHarness(doc, {
    status: {
      ok: true,
      message: 'done',
      boxes: [
        { id: 'a', status: 'done', video: { file: { filename: 'a.mp4', v: '1' }, frames: 72, fps: 24 } },
        { id: 'b', status: 'done', video: { file: { filename: 'b.mp4', v: '2' }, frames: 72, fps: 24 } },
      ],
    },
  });

  try {
    const { transport } = studio;
    assert.equal(transport.timecodeEl.hidden, false);
    assert.equal(transport.timecodeInput.hidden, true);
    assert.equal(transport.totalFrames, 144, 'syncTransport passes totalFrames to StageTransport');

    // Switch to sequence playback view (full without compiled MP4 -> h3c_sequence_player.mjs)
    studio.setView('full');
    const activeSeq = studio.activePlayer();
    assert.equal(activeSeq?.kind, 'sequence', 'expected SequencePlayer active for multi-clip timeline');
    const seqSeekCalls = [];
    const origSeek = activeSeq.player.seek.bind(activeSeq.player);
    activeSeq.player.seek = (sec, opts) => {
      seqSeekCalls.push({ sec, opts });
      return origSeek(sec, opts);
    };

    // 1) Click timecode span -> opens pre-filled input; update() during playback must NOT overwrite user input
    let selectedCount = 0;
    transport.timecodeInput.select = () => { selectedCount += 1; };
    transport.timecodeEl.click();
    assert.equal(transport.timecodeEl.hidden, true);
    assert.equal(transport.timecodeInput.hidden, false);
    assert.equal(transport.isEditingTimecode(), true);
    assert.equal(selectedCount, 1);

    transport.timecodeInput.value = '00:04:00';
    transport.update({ frame: 30, playing: true, totalFrames: 144 });
    assert.equal(transport.timecodeInput.value, '00:04:00', 'transport.update() during playback must not overwrite user input');

    // 2) Enter seeks through SequencePlayer, stops reverse shuttle & clears region playback, and restores span
    let regionCleared = false;
    studio._clearRegionPlayback = () => { regionCleared = true; };
    studio.shuttleSpeed = -2;
    let scrollFrame = null;
    const origScroll = editor.scrollCompactToFrame?.bind(editor);
    editor.scrollCompactToFrame = (f) => { scrollFrame = f; origScroll?.(f); };

    const enterEv = makeKeyEvent('Enter', transport.timecodeInput);
    transport.timecodeInput.dispatchEvent(enterEv);
    assert.equal(enterEv.defaultPrevented, true);
    assert.equal(transport.isEditingTimecode(), false);
    assert.equal(transport.timecodeInput.hidden, true);
    assert.equal(transport.timecodeEl.hidden, false);
    assert.equal(regionCleared, true, 'transport seek clears active region playback');
    assert.equal(studio.shuttleSpeed, 0, 'transport seek stops reverse shuttle');
    assert.equal(editor.playheadFrame, 96, '00:04:00 seeks to frame 96');
    assert.equal(scrollFrame, 96, 'timeline scrolls to target frame');
    assert.ok(seqSeekCalls.length > 0, 'seekTimeline invokes SequencePlayer.seek');
    assert.ok(Math.abs(seqSeekCalls[seqSeekCalls.length - 1].sec - 4.0) < 1e-6);
    assert.equal(seqSeekCalls[seqSeekCalls.length - 1].opts?.scrubbing, false);

    // 3) Shift+T opens input in single mode, relative offset +17 seeks from 96 -> 113
    const shiftTEv = makeKeyEvent('T', studio.root, { shiftKey: true, code: 'KeyT' });
    studio.key(shiftTEv);
    assert.equal(shiftTEv.defaultPrevented, true);
    assert.equal(transport.isEditingTimecode(), true);
    assert.equal(transport.timecodeInput.value, '00:04:00');
    transport.timecodeInput.value = '+17';
    transport.timecodeInput.dispatchEvent(makeKeyEvent('Enter', transport.timecodeInput));
    assert.equal(editor.playheadFrame, 113, '+17 advances playhead from 96 to 113');

    // 4) '=' opens input in single mode, clamps out-of-range jump to maxFrame (143)
    const eqEv = makeKeyEvent('=', studio.root, { code: 'Equal' });
    studio.key(eqEv);
    assert.equal(eqEv.defaultPrevented, true);
    assert.equal(transport.isEditingTimecode(), true);
    transport.timecodeInput.value = '9999';
    transport.timecodeInput.dispatchEvent(makeKeyEvent('Enter', transport.timecodeInput));
    assert.equal(editor.playheadFrame, 143, 'out-of-range frame clamps to totalFrames - 1');

    // 5) Invalid input on Enter stays open and focused with inline error feedback; typing clears error; valid dot timecode seeks
    assert.equal(transport.timecodeInput.placeholder, 'MM:SS.FF, f120, +17');
    assert.equal(transport.timecodeEl.title, 'Jump to timecode or frame (Shift+T)');
    studio.announcer.clear();
    document.activeElement = transport.timecodeEl;
    transport.openTimecodeInput();
    transport.timecodeInput.value = 'not-a-timecode';
    transport.timecodeInput.dispatchEvent(makeKeyEvent('Enter', transport.timecodeInput));
    assert.equal(transport.isEditingTimecode(), true, 'invalid input keeps timecode input open');
    assert.equal(transport.timecodeInput.hidden, false);
    assert.equal(document.activeElement, transport.timecodeInput, 'invalid input keeps focus on timecodeInput');
    assert.equal(transport.timecodeInput.getAttribute('aria-invalid'), 'true');
    assert.equal(transport.timecodeInput.classList.contains('is-invalid'), true);
    assert.equal(transport.timecodeInput.getAttribute('aria-describedby'), transport.timecodeErrorEl.id);
    assert.equal(transport.timecodeErrorEl.hidden, false, 'inline error hint is shown on invalid Enter');
    assert.equal(transport.timecodeErrorEl.textContent, 'Use MM:SS.FF, f120, or +17');
    assert.equal(studio.announcer.assertiveEl.textContent, 'Use MM:SS.FF, f120, or +17', 'invalid Enter announces error assertively via Studio announcer');
    assert.equal(editor.playheadFrame, 143, 'invalid input must not move playhead');

    // Malformed dot input also stays open with error and re-announces assertively
    const origRaf = globalThis.requestAnimationFrame;
    const rafQueue = [];
    globalThis.requestAnimationFrame = (cb) => { rafQueue.push(cb); return rafQueue.length; };
    try {
      transport.timecodeInput.value = '00:01.24';
      transport.timecodeInput.dispatchEvent(makeKeyEvent('Enter', transport.timecodeInput));
      assert.equal(transport.isEditingTimecode(), true, 'out-of-range dot frame keeps input open');
      assert.equal(transport.timecodeInput.getAttribute('aria-invalid'), 'true');
      assert.equal(studio.announcer.assertiveEl.textContent, '', 'repeated identical error clears assertive region before re-announcing');
      assert.equal(rafQueue.length, 1, 'repeated identical error schedules animation frame to re-announce');
      rafQueue.shift()();
      assert.equal(studio.announcer.assertiveEl.textContent, 'Use MM:SS.FF, f120, or +17', 'repeated invalid Enter re-announces assertively');
    } finally {
      globalThis.requestAnimationFrame = origRaf;
    }

    // Editing clears invalid state and hides error hint
    transport.timecodeInput.value = '00:02.12';
    transport.timecodeInput.dispatchEvent({ type: 'input', target: transport.timecodeInput });
    assert.equal(transport.timecodeInput.getAttribute('aria-invalid'), null, 'input event clears aria-invalid');
    assert.equal(transport.timecodeInput.getAttribute('aria-describedby'), null, 'input event clears aria-describedby');
    assert.equal(transport.timecodeInput.classList.contains('is-invalid'), false);
    assert.equal(transport.timecodeErrorEl.hidden, true, 'input event hides error hint');

    // Valid dot-formatted timecode seeks and restores focus to timecodeEl when activated from keyboard
    transport.timecodeInput.dispatchEvent(makeKeyEvent('Enter', transport.timecodeInput));
    assert.equal(transport.isEditingTimecode(), false);
    assert.equal(editor.playheadFrame, 60, '00:02.12 seeks to frame 60');
    assert.equal(document.activeElement, transport.timecodeEl, 'Enter restores focus to timecodeEl button when opened from it');

    // Seek back to 143 for subsequent assertions
    transport.openTimecodeInput();
    transport.timecodeInput.value = '143';
    transport.timecodeInput.dispatchEvent(makeKeyEvent('Enter', transport.timecodeInput));
    assert.equal(editor.playheadFrame, 143);

    // Escape clears error state and restores focus to timecodeEl when opened from timecodeEl
    document.activeElement = transport.timecodeEl;
    transport.openTimecodeInput();
    transport.timecodeInput.value = '00:60.00';
    transport.timecodeInput.dispatchEvent(makeKeyEvent('Enter', transport.timecodeInput));
    assert.equal(transport.timecodeErrorEl.hidden, false);
    transport.timecodeInput.dispatchEvent(makeKeyEvent('Escape', transport.timecodeInput, { bubbles: false }));
    assert.equal(transport.isEditingTimecode(), false);
    assert.equal(transport.timecodeInput.getAttribute('aria-invalid'), null, 'Escape clears aria-invalid');
    assert.equal(transport.timecodeErrorEl.hidden, true, 'Escape hides error hint');
    assert.equal(document.activeElement, transport.timecodeEl, 'Escape restores focus to timecodeEl button');

    // 6) Escape cancels without seeking, stops propagation, restores focus without bubbling, and does NOT dismiss Studio
    document.activeElement = transport.playButton;
    transport.openTimecodeInput();
    assert.equal(document.activeElement, transport.timecodeInput);
    transport.timecodeInput.value = '00:00:00';
    let escStopped = false;
    const escEv = makeKeyEvent('Escape', transport.timecodeInput, { bubbles: false });
    const origStop = escEv.stopPropagation.bind(escEv);
    escEv.stopPropagation = () => { escStopped = true; origStop(); };
    transport.timecodeInput.dispatchEvent(escEv);
    assert.equal(escEv.defaultPrevented, true);
    assert.equal(escStopped, true, 'Escape stops propagation');
    assert.equal(transport.isEditingTimecode(), false);
    assert.equal(editor.playheadFrame, 143, 'Escape cancels without seeking');
    assert.equal(studio.root.hidden, false, 'Escape does not dismiss Studio');
    assert.equal(document.activeElement, transport.playButton, 'Escape restores focus to previously focused Studio control');

    // 6b) Enter restores focus without bubbling; when opened from outside Studio (e.g. body), falls back to studio.root
    document.activeElement = document.body;
    transport.openTimecodeInput();
    transport.timecodeInput.value = 'f60';
    transport.timecodeInput.dispatchEvent(makeKeyEvent('Enter', transport.timecodeInput, { bubbles: false }));
    assert.equal(editor.playheadFrame, 60);
    assert.equal(document.activeElement, studio.root, 'Enter falls back to .h3cx-studio when prior activeElement was outside Studio');

    // 6c) IME composition (isComposing / keyCode 229) ignores Enter and Escape
    transport.openTimecodeInput();
    transport.timecodeInput.value = 'f10';
    transport.timecodeInput.dispatchEvent(makeKeyEvent('Enter', transport.timecodeInput, { bubbles: false, isComposing: true }));
    assert.equal(transport.isEditingTimecode(), true, 'isComposing Enter must not close timecode input');
    assert.equal(editor.playheadFrame, 60, 'isComposing Enter must not seek');
    transport.timecodeInput.dispatchEvent(makeKeyEvent('Escape', transport.timecodeInput, { bubbles: false, keyCode: 229 }));
    assert.equal(transport.isEditingTimecode(), true, 'keyCode 229 Escape must not close timecode input');
    transport.closeTimecodeInput({ restoreFocus: true });

    // 7) blur cancels without seeking and does NOT hijack focus back to prior control
    document.activeElement = transport.playButton;
    transport.openTimecodeInput();
    transport.timecodeInput.value = '00:00:00';
    document.activeElement = transport.stepFwdButton;
    transport.timecodeInput.dispatchEvent({ type: 'blur', target: transport.timecodeInput });
    assert.equal(transport.isEditingTimecode(), false);
    assert.equal(editor.playheadFrame, 60, 'blur cancels without seeking');
    assert.equal(document.activeElement, transport.stepFwdButton, 'blur must not hijack focus from newly focused element');

    // 7b) Shift+key producing '=' (e.g. QWERTZ/Spanish/Nordic Shift+0) works in single mode
    const intlEqEv = makeKeyEvent('=', studio.root, { shiftKey: true, code: 'Digit0' });
    studio.key(intlEqEv);
    assert.equal(intlEqEv.defaultPrevented, true);
    assert.equal(transport.isEditingTimecode(), true, 'Shift+0 producing "=" opens timecode input');
    transport.closeTimecodeInput();

    // 7c) Minimized timeline closes active input (and clears error) and restores timeline when opened via Shift+T / '='
    transport.openTimecodeInput();
    transport.timecodeInput.value = 'bad';
    transport.timecodeInput.dispatchEvent(makeKeyEvent('Enter', transport.timecodeInput));
    assert.equal(transport.isEditingTimecode(), true);
    assert.equal(transport.timecodeErrorEl.hidden, false);
    studio.setTimelineMinimized(true);
    assert.equal(transport.isEditingTimecode(), false, 'minimizing timeline closes active timecode input');
    assert.equal(transport.timecodeErrorEl.hidden, true, 'minimizing timeline clears timecode error');
    assert.equal(transport.timecodeInput.getAttribute('aria-invalid'), null);
    assert.equal(studio.track.hidden, true);
    const minimizedShiftT = makeKeyEvent('T', studio.root, { shiftKey: true, code: 'KeyT' });
    studio.key(minimizedShiftT);
    assert.equal(minimizedShiftT.defaultPrevented, true);
    assert.equal(studio.layout.minimized, false, 'Shift+T restores minimized timeline');
    assert.equal(studio.track.hidden, false);
    assert.equal(transport.isEditingTimecode(), true);
    transport.closeTimecodeInput();

    // 7d) Hidden mobile tab ignores Shift+T / '='; switching off mobile timeline tab closes active input
    const origMobileMatches = studio.mobileMedia.matches;
    const origMobilePage = studio.mobilePage;
    studio.mobileMedia.matches = true;
    studio.mobilePage = 'viewer';
    const mobileShiftT = makeKeyEvent('T', studio.root, { shiftKey: true, code: 'KeyT' });
    studio.key(mobileShiftT);
    assert.equal(mobileShiftT.defaultPrevented, false, 'Shift+T ignored on hidden mobile tab');
    assert.equal(transport.isEditingTimecode(), false);
    const mobileEq = makeKeyEvent('=', studio.root, { code: 'Equal' });
    studio.key(mobileEq);
    assert.equal(mobileEq.defaultPrevented, false, '"=" ignored on hidden mobile tab');
    assert.equal(transport.isEditingTimecode(), false);
    studio.mobilePage = 'timeline';
    studio.key(makeKeyEvent('T', studio.root, { shiftKey: true, code: 'KeyT' }));
    assert.equal(transport.isEditingTimecode(), true);
    studio.setMobilePage('viewer');
    assert.equal(transport.isEditingTimecode(), false, 'switching mobile tab away from timeline closes timecode input');
    studio.mobileMedia.matches = origMobileMatches;
    studio.mobilePage = origMobilePage;

    // 7e) openFocus() closes active timecode input
    transport.openTimecodeInput();
    assert.equal(transport.isEditingTimecode(), true);
    studio.openFocus('cast');
    assert.equal(transport.isEditingTimecode(), false, 'openFocus closes active timecode input');
    studio.backToViewer();

    // 8) Respects editable targets, focusPage, and WCAG 2.1.4 shortcut modes (modifier & off)
    const dummyInput = document.createElement('input');
    const eqInInput = makeKeyEvent('=', dummyInput, { code: 'Equal' });
    studio.key(eqInInput);
    assert.equal(eqInInput.defaultPrevented, false);
    assert.equal(transport.isEditingTimecode(), false);

    studio.focusPage = 'cast';
    const eqInFocus = makeKeyEvent('=', studio.root, { code: 'Equal' });
    studio.key(eqInFocus);
    assert.equal(eqInFocus.defaultPrevented, false);
    assert.equal(transport.isEditingTimecode(), false);
    studio.focusPage = null;

    // In 'modifier' mode: plain '=' and 'Shift+T' are suppressed; 'Alt+Shift+T' opens input
    studio.setShortcutMode('modifier');
    assert.equal(transport.timecodeEl.title, 'Jump to timecode or frame (Alt+Shift+T)', 'modifier mode updates timecodeEl.title to Alt+Shift+T');
    const eqMod = makeKeyEvent('=', studio.root, { code: 'Equal' });
    studio.key(eqMod);
    assert.equal(eqMod.defaultPrevented, false);
    const shiftTMod = makeKeyEvent('T', studio.root, { shiftKey: true, code: 'KeyT' });
    studio.key(shiftTMod);
    assert.equal(shiftTMod.defaultPrevented, false);
    const altShiftTMod = makeKeyEvent('T', studio.root, { altKey: true, shiftKey: true, code: 'KeyT' });
    studio.key(altShiftTMod);
    assert.equal(altShiftTMod.defaultPrevented, true);
    assert.equal(transport.isEditingTimecode(), true);
    transport.closeTimecodeInput();

    // In 'off' mode: both '=' and 'Alt+Shift+T' are suppressed
    studio.setShortcutMode('off');
    assert.equal(transport.timecodeEl.title, 'Jump to timecode or frame', 'off mode omits shortcut hint from timecodeEl.title');
    const eqOff = makeKeyEvent('=', studio.root, { code: 'Equal' });
    studio.key(eqOff);
    assert.equal(eqOff.defaultPrevented, false);
    const altShiftTOff = makeKeyEvent('T', studio.root, { altKey: true, shiftKey: true, code: 'KeyT' });
    studio.key(altShiftTOff);
    assert.equal(altShiftTOff.defaultPrevented, false);
    assert.equal(transport.isEditingTimecode(), false);

    studio.setShortcutMode('single');
    assert.equal(transport.timecodeEl.title, 'Jump to timecode or frame (Shift+T)', 'single mode restores Shift+T hint on timecodeEl.title');

    // 9) giveBack() closes active timecode input and clears error state
    transport.openTimecodeInput();
    transport.timecodeInput.value = 'bad';
    transport.timecodeInput.dispatchEvent(makeKeyEvent('Enter', transport.timecodeInput));
    assert.equal(transport.isEditingTimecode(), true);
    assert.equal(transport.timecodeErrorEl.hidden, false);
    studio.giveBack();
    assert.equal(transport.isEditingTimecode(), false, 'giveBack closes active timecode input');
    assert.equal(transport.timecodeErrorEl.hidden, true, 'giveBack clears timecode error');
    assert.equal(transport.timecodeInput.getAttribute('aria-invalid'), null);
  } finally {
    studio.giveBack();
    editor.destroy();
  }
});

test('Audio scrubbing toggle: Shift+S shortcut (no conflict with S split), StageTransport button, localStorage persistence, and stepFrames/seekTimeline passthrough', async () => {
  setupDom();
  const store = new Map();
  const prevStorage = globalThis.localStorage;
  globalThis.localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => { store.set(k, String(v)); },
    removeItem: (k) => { store.delete(k); },
  };
  try {
    const {
      CHARACTER_SHORTCUTS,
      DEFAULT_KEYMAP,
      STUDIO_SHORTCUTS,
      matchesCharacterShortcut,
      matchesActionShortcut,
    } = await import('../../web/h3c_shortcuts.mjs');
    const { StageTransport } = await import('../../web/h3c_transport.mjs');
    const { Studio } = await import('../../web/h3c_studio.mjs');

    // 1) Shortcut metadata & non-conflicting Shift+S vs S matching
    assert.equal(CHARACTER_SHORTCUTS.toggleAudioScrub.key, 's');
    assert.equal(CHARACTER_SHORTCUTS.toggleAudioScrub.code, 'KeyS');
    assert.equal(CHARACTER_SHORTCUTS.toggleAudioScrub.requireShiftInSingle, true);
    assert.ok(DEFAULT_KEYMAP.toggleAudioScrub, 'DEFAULT_KEYMAP registers toggleAudioScrub');
    const playbackGroup = STUDIO_SHORTCUTS.find((g) => g.category === 'Playback and Shuttle');
    assert.ok(
      playbackGroup?.items?.some((it) => it.action === 'toggleAudioScrub' && it.keys.join('+') === 'Shift+S'),
      'STUDIO_SHORTCUTS documents Shift+S under Playback and Shuttle',
    );

    const plainS = { key: 's', code: 'KeyS', shiftKey: false, altKey: false, ctrlKey: false, metaKey: false, repeat: false };
    const shiftS = { key: 'S', code: 'KeyS', shiftKey: true, altKey: false, ctrlKey: false, metaKey: false, repeat: false };
    const altShiftU = { key: 'U', code: 'KeyU', shiftKey: true, altKey: true, ctrlKey: false, metaKey: false, repeat: false };

    assert.equal(matchesCharacterShortcut(shiftS, 'toggleAudioScrub', 'single'), true);
    assert.equal(matchesCharacterShortcut(plainS, 'toggleAudioScrub', 'single'), false);
    assert.equal(matchesCharacterShortcut(shiftS, 'split', 'single'), false);
    assert.equal(matchesCharacterShortcut(plainS, 'split', 'single'), true);
    assert.equal(matchesActionShortcut(shiftS, 'toggleAudioScrub', 'single', 'studio'), true);
    assert.equal(matchesActionShortcut(altShiftU, 'toggleAudioScrub', 'modifier', 'studio'), true);
    assert.equal(matchesActionShortcut(shiftS, 'toggleAudioScrub', 'off', 'studio'), false);

    // 2) StageTransport mounts audioScrubButton next to stereo meter, updates aria-pressed & shortcut hints, emits h3c-toggle-audio-scrub
    const tr = new StageTransport({ fps: 24, shortcutMode: 'single' });
    assert.ok(tr.audioScrubButton, 'StageTransport exposes audioScrubButton');
    assert.equal(tr.audioScrubButton.parentNode, tr.audioMeterGroup, 'audioScrubButton is mounted in meter group next to stereo meter');
    assert.equal(tr.audioScrubButton.getAttribute('aria-pressed'), 'false');
    assert.match(tr.audioScrubButton.title, /Shift\+S/);

    const emitted = [];
    tr.root.addEventListener('h3c-toggle-audio-scrub', (ev) => emitted.push(ev.detail));
    tr.audioScrubButton.dispatchEvent({ type: 'click', target: tr.audioScrubButton, preventDefault() {}, stopPropagation() {} });
    assert.deepEqual(emitted, [{ audioScrubbing: true }]);

    tr.update({ audioScrubbing: true });
    assert.equal(tr.audioScrubButton.getAttribute('aria-pressed'), 'true');
    assert.equal(tr.snapshot().audioScrubbing, true);

    tr.setShortcutMode('modifier');
    assert.match(tr.audioScrubButton.title, /Alt\+Shift\+U/);
    tr.setShortcutMode('off');
    assert.doesNotMatch(tr.audioScrubButton.title, /Shift\+S|Alt\+Shift\+U/);

    // 3) Studio persistence under h3cx-audio-scrub, Shift+S toggle, and stepFrames / seekTimeline audition passthrough
    const seekCalls = [];
    const fakeSeqPlayer = {
      audioScrubbing: false,
      currentTime: 0.5,
      duration: 4,
      playbackRate: 1,
      paused: true,
      playlist: { segments: [{ id: 'box:c1', kind: 'box', outputStartSec: 0, outputEndSec: 4 }], clock: [[0, 96, 0]] },
      pause() {},
      seek(sec, opts) { seekCalls.push({ sec, opts }); this.currentTime = sec; },
    };
    let syncedTransport = 0;
    const announcements = [];
    const studioStub = Object.assign(Object.create(Studio.prototype), {
      _audioScrubbing: undefined,
      sequencePlayer: fakeSeqPlayer,
      announcer: { announce: (msg) => announcements.push(msg) },
      syncTransport() { syncedTransport += 1; },
      _stopReverseShuttle() {},
      _clearRegionPlayback() {},
      _effectivePlaybackRate: () => 1,
      isTimelineExpanded: () => false,
      activePlayer: () => ({ kind: 'sequence', player: fakeSeqPlayer }),
      _mediaOf: (a) => a.player,
      syncPlayhead() {},
      host: {
        editor: {
          state: { boxes: [{ id: 'c1', frames: 96 }] },
          fullLink: { hidden: true },
          status: {},
          setPlayhead() {},
        },
      },
      currentSequencePlaylist: () => fakeSeqPlayer.playlist,
      setView() {},
    });

    // Default false from empty localStorage
    assert.equal(studioStub.getAudioScrubbing(), false);

    // Toggle on -> persists '1' to h3cx-audio-scrub, updates SequencePlayer & transport
    const onVal = studioStub.toggleAudioScrubbing(undefined, { announce: true });
    assert.equal(onVal, true);
    assert.equal(store.get('h3cx-audio-scrub'), '1');
    assert.equal(fakeSeqPlayer.audioScrubbing, true);
    assert.equal(syncedTransport, 1);
    assert.match(announcements.at(-1), /on/i);

    // Fresh Studio reads persisted '1'
    const freshStub = Object.assign(Object.create(Studio.prototype), { _audioScrubbing: undefined });
    assert.equal(freshStub.getAudioScrubbing(), true);

    // stepFrames passes audition: true to SequencePlayer.seek()
    studioStub.stepFrames(1);
    assert.equal(seekCalls.length, 1);
    assert.equal(seekCalls[0].opts?.audition, true);

    // seekTimeline passes scrubbing & audition: true to SequencePlayer.seek()
    studioStub.seekTimeline(24, { scrubbing: true });
    assert.equal(seekCalls.length, 2);
    assert.equal(seekCalls[1].opts?.scrubbing, true);
    assert.equal(seekCalls[1].opts?.audition, true);

    // 4) Shortcuts Modal / Command Palette exposes toggle-audio-scrub
    const { buildStudioCommands } = await import('../../web/h3c_shortcuts_modal.mjs');
    const cmds = buildStudioCommands(studioStub);
    const scrubCmd = cmds.find((c) => c.id === 'toggle-audio-scrub');
    assert.ok(scrubCmd, 'buildStudioCommands includes toggle-audio-scrub');
    assert.equal(scrubCmd.action, 'toggleAudioScrub');
    assert.equal(scrubCmd.category, 'Playback & Shuttle');
    const prevState = studioStub.getAudioScrubbing();
    scrubCmd.run(studioStub);
    assert.equal(studioStub.getAudioScrubbing(), !prevState, 'command palette run() toggles audio scrubbing');

    // 5) Studio.key() end-to-end Shift+S works both on stage and when focus is on .h3csp-scrubber
    let splitCalls = 0;
    const keyStudio = Object.assign(studioStub, {
      isOpen: () => true,
      shortcutMode: () => 'single',
      shortcutPrefs: () => ({ mode: 'single', preset: 'h3', overrides: {} }),
      focusPage: null,
      splitAtPlayhead() { splitCalls += 1; },
      activeModal: () => null,
    });
    const makeKeyEv = (target, extra = {}) => ({
      key: 'S',
      code: 'KeyS',
      shiftKey: true,
      altKey: false,
      ctrlKey: false,
      metaKey: false,
      repeat: false,
      defaultPrevented: false,
      isComposing: false,
      target,
      preventDefault() { this.defaultPrevented = true; },
      stopPropagation() {},
      ...extra,
    });

    const beforeStageKey = keyStudio.getAudioScrubbing();
    const stageEv = makeKeyEv({ tagName: 'DIV', closest: () => null });
    keyStudio.key(stageEv);
    assert.equal(stageEv.defaultPrevented, true);
    assert.equal(keyStudio.getAudioScrubbing(), !beforeStageKey, 'Studio.key(Shift+S) toggles audio scrubbing');
    assert.equal(splitCalls, 0, 'Shift+S does not trigger splitAtPlayhead');

    // Focus on .h3csp-scrubber (<input type="range">) still toggles audio scrubbing via Shift+S
    const scrubberTarget = {
      tagName: 'INPUT',
      type: 'range',
      classList: { contains: (cls) => cls === 'h3csp-scrubber' },
      closest: (sel) => (sel === '.h3csp-scrubber' ? scrubberTarget : null),
    };
    const beforeScrubKey = keyStudio.getAudioScrubbing();
    const scrubberEv = makeKeyEv(scrubberTarget);
    keyStudio.key(scrubberEv);
    assert.equal(scrubberEv.defaultPrevented, true);
    assert.equal(keyStudio.getAudioScrubbing(), !beforeScrubKey, 'Shift+S works while .h3csp-scrubber has focus');
  } finally {
    globalThis.localStorage = prevStorage;
  }
});

