import test from 'node:test';
import assert from 'node:assert/strict';
import {buttonNamed, findAll, installDom} from './fake_dom.mjs';

installDom();
const element = Object.getPrototypeOf(document.createElement('div'));
element.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 1200, bottom: 800, width: 1200, height: 800});
if (!('validity' in element)) Object.defineProperty(element, 'validity', {get: () => ({valid: true})});
if (!('isConnected' in element)) Object.defineProperty(element, 'isConnected', {get() { return !!this.parentNode; }});
element.querySelectorAll ??= function (selector) {
  const match = (node) => {
    if (selector === 'details') return node.tagName === 'DETAILS';
    if (selector === 'video:not(.h3cx-live)') return node.tagName === 'VIDEO' && !node.classList?.contains?.('h3cx-live');
    if (selector === '.h3cx-live') return node.classList?.contains?.('h3cx-live');
    if (selector === '.h3cf-input[aria-expanded="true"]') {
      return node.classList?.contains?.('h3cf-input') && node.getAttribute?.('aria-expanded') === 'true';
    }
    if (selector.startsWith('.')) return node.classList?.contains?.(selector.slice(1));
    if (selector.startsWith('[')) {
      const m = /^\[([^=\]]+)(?:="([^"]*)")?\]$/.exec(selector);
      if (!m) return false;
      const val = node.getAttribute?.(m[1]);
      return m[2] === undefined ? val != null : val === m[2];
    }
    return node.tagName === selector.toUpperCase();
  };
  return findAll(this, (n) => n !== this && match(n));
};
element.querySelector ??= function (selector) { return this.querySelectorAll(selector)[0] ?? null; };
element.matches ??= function (selector) {
  return selector.split(',').some((part) => {
    const s = part.trim();
    if (s === '.h3cx-message') return this.classList?.contains?.('h3cx-message');
    if (s === '.h3cx-live') return this.classList?.contains?.('h3cx-live');
    if (s === 'video:not(.h3cx-live)') return this.tagName === 'VIDEO' && !this.classList?.contains?.('h3cx-live');
    if (s.startsWith('[contenteditable]')) {
      const ce = this.getAttribute?.('contenteditable');
      return ce != null && ce !== 'false';
    }
    if (s.startsWith('.')) return this.classList?.contains?.(s.slice(1));
    return this.tagName === s.toUpperCase();
  });
};
element.closest ??= function (selector) {
  for (let cur = this; cur; cur = cur.parentNode) {
    if (cur.matches?.(selector)) return cur;
  }
  return null;
};
element.setCustomValidity ??= () => {};
element.focus = function () { document.activeElement = this; };
element.blur = function () { if (document.activeElement === this) document.activeElement = null; };
element.scrollIntoView ??= () => {};
element.insertBefore ??= function (node, ref) {
  node.parentNode?.removeChild(node);
  const idx = ref ? this.childNodes.indexOf(ref) : -1;
  if (idx < 0) this.childNodes.push(node);
  else this.childNodes.splice(idx, 0, node);
  node.parentNode = this;
};
if (!('nextSibling' in element)) {
  Object.defineProperty(element, 'nextSibling', {
    get() {
      const siblings = this.parentNode?.childNodes ?? [];
      const i = siblings.indexOf(this);
      return i >= 0 ? siblings[i + 1] ?? null : null;
    },
  });
}
if (!('previousSibling' in element)) {
  Object.defineProperty(element, 'previousSibling', {
    get() {
      const siblings = this.parentNode?.childNodes ?? [];
      const i = siblings.indexOf(this);
      return i > 0 ? siblings[i - 1] ?? null : null;
    },
  });
}
element.showModal ??= function () { this.open = true; };
element.close ??= function () { this.open = false; };
const origCreate = document.createElement;
document.createElement = (tag) => {
  const node = origCreate(tag);
  Object.defineProperty(node, 'src', {
    get: () => node.getAttribute('src'),
    set: (v) => node.setAttribute('src', v),
  });
  Object.defineProperty(node, 'href', {
    get: () => node.getAttribute('href'),
    set: (v) => node.setAttribute('href', v),
  });
  if (tag === 'video') {
    node.currentTime = 0;
    node.paused = true;
    node.playbackRate = 1;
    node.play = () => { node.paused = false; return Promise.resolve(); };
    node.pause = () => { node.paused = true; };
    node.load = () => {};
  }
  node.style.setProperty ??= function (k, v) { this[k] = v; };
  node.style.removeProperty ??= function (k) { delete this[k]; };
  return node;
};
document.body = document.createElement('body');
document.documentElement = document.createElement('html');
document.addEventListener ??= () => {};
document.removeEventListener ??= () => {};
globalThis.window ??= globalThis;
globalThis.innerWidth = 1440;
globalThis.innerHeight = 900;
globalThis.matchMedia ??= () => ({matches: false, addEventListener() {}, removeEventListener() {}});
globalThis.getComputedStyle ??= () => new Proxy({}, {get: () => ''});
globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
globalThis.requestAnimationFrame ??= () => 0;
globalThis.CustomEvent ??= class CustomEvent {
  constructor(type, init = {}) {
    this.type = type;
    this.bubbles = !!init.bubbles;
    this.detail = init.detail;
  }
  preventDefault() {}
  stopPropagation() {}
};

const {renderSeamPills, JoinBridgeInspector} = await import('../../web/h3c_seam_pill.mjs');
const {Studio} = await import('../../web/h3c_studio.mjs');
const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');
const {idleWatch} = await import('../../web/h3c_render_watch.mjs');
const tracks = await import('../../web/h3c_tracks.mjs');

function makeKeyEvent(key, target, opts = {}) {
  let prevented = false;
  let stopped = false;
  return {
    type: 'keydown',
    key,
    target,
    ctrlKey: !!opts.ctrlKey,
    metaKey: !!opts.metaKey,
    altKey: !!opts.altKey,
    shiftKey: !!opts.shiftKey,
    bubbles: true,
    preventDefault() { prevented = true; },
    stopPropagation() { stopped = true; },
    stopImmediatePropagation() { stopped = true; },
    get defaultPrevented() { return prevented; },
    get propagationStopped() { return stopped; },
  };
}

function makeHost(docOverride = null) {
  const doc = docOverride ?? {
    version: 1,
    prompt: 'Cinematic 35mm.',
    story: {title: 'Rainy Porch', premise: 'A letter arrives.', rules: '', template: '', idea_images: [], continuity_notes: ''},
    boxes: [
      {id: 'b1', frames: 48, exact: true, prompt: 'Wide porch.', beat: 'Answers door.', seed: 101, cut: true, memory: 'off', first: 'image1'},
      {id: 'b2', frames: 48, exact: true, prompt: 'Opens envelope.', beat: 'Reads letter.', seed: 102, cut: false, memory: 'off', story_outdated: true},
      {id: 'b3', frames: 48, exact: true, prompt: 'Looks up.', beat: 'Turns to street.', seed: 103, cut: true, new_scene: true, memory: 'off'},
    ],
  };
  let text = JSON.stringify(doc);
  const editorHost = {
    read: () => text,
    write: (v) => { text = v; },
    context: () => 22,
    connected: () => ({
      images: [{name: 'image1', title: 'Porch', preview: '/view/p.png'}],
      audios: [{name: 'audio1', title: 'Rain'}],
      videos: [],
      video_audios: [],
    }),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    changed() {},
    undoStep() {},
    async queue() {},
  };
  const editor = new TimelineEditor(editorHost);
  editor.setStatus({
    ok: true,
    message: '3/3 done',
    full_video: {file: {filename: 'full.mp4', subfolder: 's', type: 'output'}},
    full_video_clock: [[0, 144, 0, 1]],
    boxes: [
      {id: 'b1', status: 'done', video: {file: {filename: 'b1.mp4', subfolder: 's', type: 'output'}}},
      {id: 'b2', status: 'done', video: {file: {filename: 'b2.mp4', subfolder: 's', type: 'output'}}},
      {id: 'b3', status: 'done', video: {file: {filename: 'b3.mp4', subfolder: 's', type: 'output'}}},
    ],
  });
  const savedBar = document.createElement('div');
  savedBar.textContent = 'Saved';
  return {
    editor,
    savedBar,
    node: {id: 11},
    title: () => 'Rainy Porch',
    sequenceName: () => 'rainy_porch',
    watch: () => idleWatch(),
    runningBox: () => null,
    titleOf: () => '',
    viewUrl: (file) => `/view?filename=${file.filename}`,
    history: {canUndo: true, canRedo: false, index: 0, entries: [{label: 'Initial', time: Date.now()}], endGroup() {}},
    saved: {flush: async () => {}},
    projectStore: {
      projectId: 'proj-3',
      loadProject: async () => ({project: {id: 'proj-3', revision: 1}, checkpoints: []}),
      saveCheckpoint: async () => ({ok: true}),
      restoreCheckpoint: async () => ({ok: true}),
      deleteCheckpoint: async () => ({ok: true}),
    },
    storyClient: {
      loadSettings: async () => ({ok: true, active_backend: 'comfy_node', settings: {preferred_backend: 'auto'}}),
      getTemplates: async () => ({templates: [], folder: ''}),
    },
    undo() { this.undoCalls = (this.undoCalls ?? 0) + 1; },
    redo() { this.redoCalls = (this.redoCalls ?? 0) + 1; },
    stop() {},
  };
}

test('zero-width seam pills keep clip boundaries aligned with ruler, waveforms and timed text', () => {
  const doc = {
    version: 1,
    requires: [tracks.FEATURE],
    tracks: [
      {id: 'v1', type: 'video', name: 'Video 1'},
      {id: 'a1', type: 'audio', name: 'Audio 1'},
      {id: 't1', type: 'text', name: 'Text 1'},
    ],
    boxes: [
      {id: 'b1', track: 'v1', start: 0, frames: 48, exact: true, cut: true, prompt: 'Clip 1.', first: 'image1'},
      {id: 'b2', track: 'v1', start: 48, frames: 48, exact: true, cut: false, prompt: 'Clip 2.'},
      {id: 'b3', track: 'v1', start: 96, frames: 48, exact: true, cut: true, new_scene: true, prompt: 'Clip 3.'},
    ],
    audio_clips: [
      {slot: 'audio1', track: 'a1', title: 'Rain', start: 2, source_start: 0, duration: 2, source_duration: 10, peaks: [0.5, 0.8]},
    ],
    text_lanes: [
      {
        track: 't1',
        attachment: {
          source: 'whisper.json',
          start: 0,
          source_start: 0,
          sync_audio: false,
          cues: [{start: 2, end: 4, text: 'At frame 48'}],
        },
      },
    ],
    bridges: [{before: 'b3', frames: 29, mode: 'insert', prompt: 'Match cut'}],
  };

  const host = makeHost(doc);
  const studio = new Studio();
  studio.open(host);

  const editor = host.editor;
  // Pin span to exact totalFrames (144) to test exact 48/144 = 33.3333...% alignment across every lane.
  editor.span = 144;
  editor.renderTrack();

  for (const zoom of [1, 4]) {
    studio.setZoom(zoom);
    editor.span = 144;
    editor.renderTrack();

    const trackClips = findAll(editor.trackEditor.rows, (n) => n.classList?.contains?.('h3ct-track-clip'));
    const clip1 = trackClips.find((n) => n.getAttribute('aria-label') === 'Clip 1');
    const clip2 = trackClips.find((n) => n.getAttribute('aria-label') === 'Clip 2');
    const clip3 = trackClips.find((n) => n.getAttribute('aria-label') === 'Clip 3');
    assert.ok(clip1 && clip2 && clip3, 'all 3 clips render in TrackEditor');

    const expectedLeft = `${100 * 48 / 144}%`;
    assert.equal(clip2.style.left, expectedLeft, `zoom ${zoom}x: clip 2 left is exact 48/144 ratio`);

    const anchors = findAll(editor.trackEditor.rows, (n) => n.classList?.contains?.('h3m-seam-anchor'));
    assert.ok(anchors.length >= 2, `zoom ${zoom}x: seam pill anchors render at boundaries`);
    const seam1 = anchors.find((n) => n.dataset?.seamIndex === '1');
    const seam2 = anchors.find((n) => n.dataset?.seamIndex === '2');
    assert.ok(seam1 && seam2, 'seam anchors 1 and 2 exist');
    assert.equal(seam1.style.width, '0px', 'seam pill anchor contributes 0px horizontal width');
    assert.equal(seam1.style.position, 'absolute', 'seam pill anchor is position: absolute');
    assert.equal(seam1.style.left, clip2.style.left, `zoom ${zoom}x: seam pill 1 left matches clip 2 left exactly`);
    assert.equal(seam2.style.left, clip3.style.left, `zoom ${zoom}x: seam pill 2 left matches clip 3 left exactly`);

    // Bridge badge styling on seam 2 (insertion bridge before b3)
    const pill2 = seam2.querySelector('.h3m-seam-pill');
    assert.ok(pill2, 'seam 2 has interactive pill button');
    assert.match(pill2.getAttribute('aria-label'), /Bridge/i);
    assert.equal(pill2.dataset.bridge, 'insert');

    // Audio window at 48..96 (start=2s) and timed text cue at 48..96 (start=2s) match clip 2 left exactly
    const audioClip = findAll(editor.audioLanes.lanes, (n) => n.classList?.contains?.('h3ct-audio-clip'))[0];
    const textCue = findAll(editor.trackEditor.rows, (n) => n.classList?.contains?.('h3ct-text-cue'))[0];
    assert.ok(audioClip, 'audio clip renders');
    assert.ok(textCue, 'timed text cue renders');
    assert.equal(audioClip.style.left, clip2.style.left, `zoom ${zoom}x: audio clip aligns identically with clip 2`);
    assert.equal(textCue.style.left, clip2.style.left, `zoom ${zoom}x: timed text cue aligns identically with clip 2`);
  }

  // Permanent .h3ct-stills strip is absent from the Timeline lane and Studio root
  assert.equal(findAll(editor.laneEl, (n) => n.classList?.contains?.('h3ct-stills')).length, 0, 'permanent .h3ct-stills strip is absent from Timeline lane');
  const toolbarPrepBtns = findAll(studio.track, (n) => n.tagName === 'BUTTON' && /Prepare all still prompts/i.test(n.textContent || ''));
  assert.equal(toolbarPrepBtns.length, 0, 'Prepare all still prompts is not in Timeline dock');

  // 4px .h3m-guide-bar marker renders on Clip 1 (which has first: 'image1') and NOT on Clip 2 (no guides)
  const trackClips = findAll(editor.trackEditor.rows, (n) => n.classList?.contains?.('h3ct-track-clip'));
  const clip1 = trackClips.find((n) => n.getAttribute('aria-label') === 'Clip 1');
  const clip2 = trackClips.find((n) => n.getAttribute('aria-label') === 'Clip 2');
  const guideBar1 = findAll(clip1, (n) => n.classList?.contains?.('h3m-guide-bar'))[0];
  const guideBar2 = findAll(clip2, (n) => n.classList?.contains?.('h3m-guide-bar'))[0];
  assert.ok(guideBar1, '4px .h3m-guide-bar renders on clip with guides');
  assert.equal(guideBar1.style.height, '4px', 'guide bar is 4px tall');
  assert.equal(guideBar2, undefined, 'clip without guides has no .h3m-guide-bar');

  // Clicking the guide bar opens Guides tab
  guideBar1.click();
  assert.equal(editor.activeTab, 'guides', 'clicking .h3m-guide-bar opens Guides tab');

  // Standalone renderSeamPills API check (including replacement bridge styling)
  const standalone = document.createElement('div');
  const replaceState = structuredClone(editor.state);
  replaceState.bridges = [{before: 'b3', mode: 'replace', left: 15, right: 14, prompt: 'Replace join'}];
  let picked = null;
  renderSeamPills(standalone, replaceState, {
    totalFrames: 144,
    selectedSeamIndex: 1,
    onSelectSeam: (idx) => { picked = idx; },
  });
  const standaloneAnchors = findAll(standalone, (n) => n.classList?.contains?.('h3m-seam-anchor'));
  assert.equal(standaloneAnchors.length, 2);
  assert.equal(standaloneAnchors[0].style.width, '0px');
  assert.equal(standaloneAnchors[0].style.left, `${100 * 48 / 144}%`);
  const replacePill = standaloneAnchors[1].querySelector('.h3m-seam-pill');
  assert.equal(replacePill.dataset.bridge, 'replace', 'replacement bridge pill carries replace styling');
  assert.equal(replacePill.classList.contains('is-bridge-replace'), true);
  standaloneAnchors[0].querySelector('.h3m-seam-pill').click();
  assert.equal(picked, 1);

  studio.close();
  editor.destroy();
});

test('clicking a seam pill or clip Join chip switches inspector to Join & Bridge with ComboField join note', () => {
  const host = makeHost();
  const studio = new Studio();
  studio.open(host);
  const editor = host.editor;

  // Click seam pill 1 in sequential track
  const pill1 = findAll(editor.trackEl, (n) => n.classList?.contains?.('h3m-seam-pill') && n.dataset?.seamIndex === '1')[0];
  assert.ok(pill1, 'seam pill 1 exists on sequential track');
  assert.match(pill1.getAttribute('aria-label'), /Continue/i);
  pill1.click();

  assert.equal(studio.inspectorTarget.kind, 'join', 'clicking seam pill switches inspector to Join & Bridge');
  assert.equal(studio.pages.join.hidden, false, 'Join & Bridge inspector pane is visible');
  assert.equal(editor.selected, 1, 'seam pill 1 selects clip 2');

  // Edit Join cue via ComboField -> updates box.join.note
  const joinInput = editor.joinNoteCombo.input;
  joinInput.value = 'Match cut on action';
  joinInput.fire('input');
  assert.equal(editor.state.boxes[1].join?.note, 'Match cut on action', 'editing Join cue updates box.join.note');

  // Play join dispatches h3c-play-region
  const playedRegions = [];
  studio.root.addEventListener('h3c-play-region', (ev) => playedRegions.push(ev.detail));
  assert.equal(editor.joinPlayButton.hidden, false, 'Play join button is visible for rendered seam');
  editor.joinPlayButton.click();
  assert.equal(playedRegions.length, 1, 'Play join dispatches h3c-play-region to Studio Stage');

  // Switch back to clip inspector and click Clip header Join chip
  studio.setInspectorContext('clip', {box: editor.box().id});
  assert.equal(studio.inspectorTarget.kind, 'clip');
  editor.joinChipButton.click();
  assert.equal(studio.inspectorTarget.kind, 'join', 'clicking Join chip switches inspector to Join & Bridge');

  // Standalone JoinBridgeInspector check
  const standaloneJoin = new JoinBridgeInspector();
  standaloneJoin.render(editor.state, 1, editor);
  assert.equal(standaloneJoin.joinNoteCombo.value, 'Match cut on action');
  standaloneJoin.destroy();

  studio.close();
  editor.destroy();
});

test('Story changed badge and + Clip incremental loop work directly from Timeline', () => {
  const host = makeHost();
  const studio = new Studio();
  studio.open(host);
  const editor = host.editor;

  // Clip 2 has story_outdated: true -> renders amber Story changed badge; Clip 1 does not
  const clips = findAll(editor.trackEl, (n) => n.classList?.contains?.('h3ct-box'));
  assert.equal(clips.length, 3);
  const badge1 = findAll(clips[0], (n) => n.classList?.contains?.('h3m-clip-story-badge'))[0];
  const badge2 = findAll(clips[1], (n) => n.classList?.contains?.('h3m-clip-story-badge'))[0];
  assert.equal(badge1, undefined, 'Clip 1 has no Story changed badge');
  assert.ok(badge2, 'Clip 2 renders Story changed badge');
  assert.equal(badge2.textContent.trim(), 'Story changed');
  assert.ok(badge2.classList.contains('h3m-badge-warn'), 'badge uses amber warning token class');

  // Clicking + Clip in Timeline toolbar appends a clip and focuses Beat input in Write tab
  editor.setTab('takes');
  editor.addButton.click();
  assert.equal(editor.state.boxes.length, 4, '+ Clip appends a new clip');
  assert.equal(editor.selected, 3, 'newly added clip is selected');
  assert.equal(editor.activeTab, 'write', 'Inspector switches to Write tab');
  assert.equal(document.activeElement, editor.beatInput, 'Beat input is focused after + Clip');

  // Trailing + Clip button on track also appends clip and focuses Beat input
  const trailingAdd = findAll(editor.trackEl, (n) => n.classList?.contains?.('h3m-trailing-add'))[0];
  assert.ok(trailingAdd, 'trailing + Clip button renders on track');
  trailingAdd.click();
  assert.equal(editor.state.boxes.length, 5, 'trailing + Clip appends clip');
  assert.equal(document.activeElement, editor.beatInput, 'Beat input focused after trailing + Clip');

  // [+ Track ▾] toolbar control exists in timeline dock
  const addTrackBtn = findAll(studio.track, (n) => n.classList?.contains?.('h3m-add-track-btn'))[0];
  assert.ok(addTrackBtn, '+ Track button exists in Timeline toolbar');

  studio.close();
  editor.destroy();
});

test('CapCut shortcuts fire on stage/timeline and stay silent while typing in Beat, Prompt or ComboField', () => {
  const host = makeHost();
  const studio = new Studio();
  studio.open(host);
  const editor = host.editor;

  // Ensure Stage has an active video element (full video)
  studio.setView('full');
  const video = studio.screen.querySelector('video:not(.h3cx-live)');
  assert.ok(video, 'Stage has a video element');
  assert.equal(video.paused, true);

  document.activeElement = studio.root;

  // Space toggles play/pause
  studio.key(makeKeyEvent(' ', studio.root));
  assert.equal(video.paused, false, 'Space starts playback');
  studio.key(makeKeyEvent(' ', studio.root));
  assert.equal(video.paused, true, 'Space pauses playback');

  // L / K / J shuttle (+1x / 0 / -1x)
  studio.key(makeKeyEvent('l', studio.root));
  assert.equal(studio.shuttleRate, 1, 'L shuttles forward +1x');
  assert.equal(video.paused, false);
  studio.key(makeKeyEvent('k', studio.root));
  assert.equal(studio.shuttleRate, 0, 'K stops shuttle (0)');
  assert.equal(video.paused, true);
  video.currentTime = 2;
  studio.key(makeKeyEvent('j', studio.root));
  assert.equal(studio.shuttleRate, -1, 'J shuttles reverse -1x');
  studio.key(makeKeyEvent('k', studio.root));
  assert.equal(studio.shuttleRate, 0, 'K stops reverse shuttle');

  // ArrowRight / ArrowLeft step ±1 frame
  editor.setPlayhead(24);
  video.currentTime = 1;
  studio.key(makeKeyEvent('ArrowRight', studio.root));
  assert.equal(editor.playheadFrame, 25, 'ArrowRight steps +1 frame');
  studio.key(makeKeyEvent('ArrowLeft', studio.root));
  assert.equal(editor.playheadFrame, 24, 'ArrowLeft steps -1 frame');

  // S splits clip at playhead (frame 24 inside clip 1 [0..48])
  const countBeforeSplit = editor.state.boxes.length;
  studio.key(makeKeyEvent('s', studio.root));
  assert.equal(editor.state.boxes.length, countBeforeSplit + 1, 'S splits clip at playhead');

  // Delete deletes selected clip
  const countBeforeDelete = editor.state.boxes.length;
  studio.key(makeKeyEvent('Delete', studio.root));
  assert.equal(editor.state.boxes.length, countBeforeDelete - 1, 'Delete removes selected clip');

  // Escape dismisses open drawer
  studio.openDrawer('story');
  assert.equal(studio.activeDrawer, 'story');
  studio.key(makeKeyEvent('Escape', studio.root));
  assert.equal(studio.activeDrawer, null, 'Escape collapses open drawer');

  // Silence guard: shortcuts MUST stay completely silent inside Beat textarea, Prompt textarea, select, contenteditable, and open ComboField!
  const editableDiv = document.createElement('div');
  editableDiv.setAttribute('contenteditable', 'true');
  editableDiv.setAttribute('aria-label', 'Editable div');
  studio.root.append(editableDiv);
  const silentTargets = [
    editor.beatInput,
    editor.promptEl,
    editor.joinSelect,
    editableDiv,
    editor.joinNoteCombo.input,
  ];
  editor.joinNoteCombo.open();
  assert.equal(editor.joinNoteCombo.input.getAttribute('aria-expanded'), 'true', 'ComboField is open');

  for (const field of silentTargets) {
    document.activeElement = field;
    const boxesBefore = editor.state.boxes.length;
    const frameBefore = editor.playheadFrame;
    const pausedBefore = video.paused;
    for (const k of [' ', 'j', 'k', 'l', 'ArrowLeft', 'ArrowRight', 's', 'Delete', 'Backspace']) {
      studio.key(makeKeyEvent(k, field));
    }
    assert.equal(video.paused, pausedBefore, `shortcuts ignored while typing in ${field.getAttribute('aria-label')}`);
    assert.equal(editor.playheadFrame, frameBefore, `frame step ignored while typing in ${field.getAttribute('aria-label')}`);
    assert.equal(editor.state.boxes.length, boxesBefore, `S/Delete ignored while typing in ${field.getAttribute('aria-label')}`);
  }

  editor.joinNoteCombo.close();
  studio.close();
  editor.destroy();
});

test('Fix Round 1: track menu overflow, opaque Story changed contrast, stepFrame videoClock clamp, focus isolation, and validated multi-track split', () => {
  const host = makeHost();
  const studio = new Studio();
  studio.open(host);
  const editor = host.editor;

  // 1. CSS checks: .h3cx-track uses overflow: visible so [+ Track ▾] is never clipped; mobile opens downward;
  //    .h3m-clip-story-badge uses opaque #2D2212 background (WCAG > 8:1 contrast).
  const themeCss = document.getElementById('h3m-style')?.textContent ?? '';
  assert.match(themeCss, /\.h3cx-track\s*\{[^}]*overflow:\s*visible;/, '.h3cx-track allows [+ Track] popover overflow');
  assert.match(themeCss, /\.h3cx-studio\[data-mobile-page="timeline"\]\s+\.h3m-track-menu\s*\{[^}]*top:\s*calc\(100%\s*\+\s*4px\)/, 'mobile [+ Track] opens downward');
  assert.match(themeCss, /\.h3m-clip-story-badge\s*\{[^}]*background:\s*#2D2212;/, '.h3m-clip-story-badge uses opaque dark amber surface');

  // 2. stepFrame routes through seekTimeline/videoClock and clamps video.currentTime at upper bound (even with insertion bridge clock)
  editor.setStatus({
    ok: true,
    message: '3/3 done',
    full_video: {file: {filename: 'full.mp4', subfolder: 's', type: 'output'}},
    // 48f clip 1 (0..48), 24f insertion bridge (48..72 output, stays at timeline frame 48), 96f clips 2+3 (72..168 output)
    full_video_clock: [[0, 48, 0, 1], [48, 24, 48, 0], [72, 96, 48, 1]],
    boxes: [
      {id: 'b1', status: 'done', video: {file: {filename: 'b1.mp4', subfolder: 's', type: 'output'}}},
      {id: 'b2', status: 'done', video: {file: {filename: 'b2.mp4', subfolder: 's', type: 'output'}}},
      {id: 'b3', status: 'done', video: {file: {filename: 'b3.mp4', subfolder: 's', type: 'output'}}},
    ],
  });
  studio.setView('full');
  const video = studio.screen.querySelector('video:not(.h3cx-live)');
  assert.ok(video);

  // Step across the insertion bridge boundary: timeline frame 48 maps to output frame 72 (3.0s) in videoClock!
  editor.setPlayhead(47);
  studio.key(makeKeyEvent('ArrowRight', studio.root));
  assert.equal(editor.playheadFrame, 48);
  assert.equal(video.currentTime, 3, 'stepFrame routes through seekTimeline/videoClock past insertion bridge');

  // Step past upper bound (total = 144) must clamp video.currentTime instead of advancing unbounded
  editor.setPlayhead(144);
  studio.key(makeKeyEvent('ArrowRight', studio.root));
  const clampedTime = video.currentTime;
  studio.key(makeKeyEvent('ArrowRight', studio.root));
  assert.equal(video.currentTime, clampedTime, 'stepFrame clamps video.currentTime at timeline end');
  assert.equal(editor.playheadFrame, 144);

  // 3. Space on <summary>, <a>, and [role="button"] does not toggle Stage playback;
  //    ArrowLeft/Right on focused audio clip stops propagation without stepping Stage playhead.
  video.paused = true;
  const summary = document.createElement('summary');
  const link = document.createElement('a');
  const roleBtn = document.createElement('div');
  roleBtn.setAttribute('role', 'button');
  studio.root.append(summary, link, roleBtn);
  for (const target of [summary, link, roleBtn]) {
    document.activeElement = target;
    studio.key(makeKeyEvent(' ', target));
    assert.equal(video.paused, true, `Space on <${target.tagName}> does not toggle Stage playback`);
  }
  document.activeElement = studio.root;
  studio.close();
  editor.destroy();

  // Audio clip ArrowRight nudges audio clip and stops propagation; TrackEditor clip Space stops propagation.
  const trackDoc = {
    version: 1,
    requires: [tracks.FEATURE],
    tracks: [
      {id: 'v1', type: 'video', name: 'Video 1'},
      {id: 'v2', type: 'video', name: 'Video 2'},
      {id: 'a1', type: 'audio', name: 'Audio 1'},
    ],
    boxes: [
      {id: 'b1', track: 'v1', start: 0, frames: 73, exact: false, cut: true, prompt: 'Clip 1.'},
      {id: 'b2', track: 'v1', start: 73, frames: 48, exact: true, cut: false, prompt: 'Clip 2.'},
      {id: 'b3', track: 'v2', start: 24, frames: 48, exact: true, cut: true, prompt: 'Overlap clip.'},
    ],
    audio_clips: [
      {slot: 'audio1', track: 'a1', title: 'Rain', start: 1, source_start: 0, duration: 2, source_duration: 10, peaks: [0.5]},
    ],
    overlap_switches: [
      {id: 'sw1', from: 'b1', to: 'b3', at: 39, fade: 6, sound: 'screen'},
    ],
  };
  const trackHost = makeHost(trackDoc);
  const trackStudio = new Studio();
  trackStudio.open(trackHost);
  const tEd = trackHost.editor;
  trackStudio.setView('full');
  const tVideo = trackStudio.screen.querySelector('video:not(.h3cx-live)');
  tVideo.paused = true;
  tEd.setPlayhead(10);

  const audioClipEl = findAll(tEd.audioLanes.lanes, (n) => n.classList?.contains?.('h3ct-audio-clip'))[0];
  assert.ok(audioClipEl);
  const arrowEv = makeKeyEvent('ArrowRight', audioClipEl);
  audioClipEl.dispatchEvent(arrowEv);
  assert.equal(arrowEv.propagationStopped, true, 'audio clip ArrowRight stops propagation');
  assert.equal(tEd.playheadFrame, 10, 'audio clip ArrowRight does not step Stage playhead');

  const trackClipEl = findAll(tEd.trackEditor.rows, (n) => n.classList?.contains?.('h3ct-track-clip'))[0];
  assert.ok(trackClipEl);
  const spaceEv = makeKeyEvent(' ', trackClipEl);
  trackClipEl.dispatchEvent(spaceEv);
  assert.equal(spaceEv.propagationStopped, true, 'TrackEditor clip Space stops propagation');
  assert.equal(tVideo.paused, true, 'TrackEditor clip Space does not toggle Stage playback');

  // 4. Multi-track splitAtPlayhead validates overlap_switches (rejects conflicting split cleanly without mutation)
  const beforeConflict = JSON.stringify(tEd.state);
  tEd.select(0);
  const conflictResult = tEd.splitAtPlayhead(39); // lands on snapped boundary 39, right through sw1 (at: 39, fade: 6)
  assert.equal(conflictResult, false, 'split conflicting with overlap_switch is refused');
  assert.equal(JSON.stringify(tEd.state), beforeConflict, 'refused split leaves state untouched');
  assert.match(tEd.trackEditor.message.textContent, /overlap switch/i, 'refused split surfaces clear message');

  // 5. Multi-track splitAtPlayhead with extra !== 0 shifts downstream clips so adjacent Continue stays abutting and valid
  tEd.state.overlap_switches = [];
  tEd.commit();
  tEd.select(0); // b1: frames=73 (non-exact, fresh), cut at 25 -> leftFrames=22, rightFrames=56 (22+56=78, extra=+5)
  // Also test negative extra: set b1 frames=90 (17*5+5), cut at 45 -> snapFrames(45, true)=39, snapFrames(45, true)=39 -> 39+39=78, extra=-12!
  tEd.state.boxes[0].frames = 90;
  tEd.state.boxes[1].start = 90;
  tEd.commit();
  const splitOk = tEd.splitAtPlayhead(45);
  assert.equal(splitOk, true, 'non-exact multi-track split with negative extra succeeds');
  assert.doesNotThrow(() => tracks.validate(tEd.state), 'split result passes tracks.validate');
  const [leftBox, rightBox, downstreamBox] = [tEd.state.boxes[0], tEd.state.boxes[1], tEd.state.boxes[2]];
  assert.equal(leftBox.frames + rightBox.frames, 78, 'non-exact split lands on valid H3 17k+5 grid');
  assert.equal(rightBox.start, leftBox.start + leftBox.frames);
  assert.equal(downstreamBox.start, rightBox.start + rightBox.frames, 'downstream Continue clip shifts cleanly to stay abutting with zero gap');

  trackStudio.close();
  tEd.destroy();
});
