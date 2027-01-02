import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { findAll, installDom } from './fake_dom.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');

function setupStudioDom() {
  installDom();
  const body = document.createElement('body');
  const docEl = document.createElement('html');
  document.body = body;
  document.documentElement = docEl;
  const proto = Object.getPrototypeOf(document.createElement('div'));
  Object.defineProperty(proto, 'isConnected', {
    configurable: true,
    get() {
      let cur = this;
      while (cur) {
        if (cur === document.body || cur === document.head) return true;
        cur = cur.parentNode;
      }
      return false;
    },
  });
  proto.getBoundingClientRect ??= () => ({ left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100 });
  proto.getClientRects ??= () => [proto.getBoundingClientRect()];
  proto.setCustomValidity ??= () => {};
  proto.checkValidity ??= () => true;
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
  proto.focus = function focus() { document.activeElement = this; };
  proto.blur = function blur() { if (document.activeElement === this) document.activeElement = null; };
  proto.close ??= function close() { this.open = false; };
  proto.showModal ??= function showModal() { this.open = true; };
  proto.play ??= function play() { this.paused = false; return Promise.resolve(); };
  proto.pause ??= function pause() { this.paused = true; };
  proto.load ??= function load() {};
  proto.insertBefore ??= function insertBefore(node, ref) {
    if (!node) return node;
    if (node.parentNode) node.remove();
    const idx = ref ? this.children.indexOf(ref) : -1;
    if (idx < 0) this.append(node);
    else {
      node.parentNode = this;
      this.children.splice(idx, 0, node);
    }
    return node;
  };
  proto.matches ??= function matches(selector) {
    const tag = this.tagName?.toLowerCase() ?? '';
    return selector.split(',').some((raw) => {
      const s = raw.trim();
      if (!s) return false;
      if (s === tag) return true;
      if (s.startsWith('.') && this.classList?.contains(s.slice(1))) return true;
      return false;
    });
  };
  proto.closest ??= function closest(selector) {
    for (let cur = this; cur; cur = cur.parentNode) {
      if (cur.matches?.(selector)) return cur;
    }
    return null;
  };
  proto.querySelectorAll ??= function querySelectorAll(selector) {
    const parts = selector.split(',').map((p) => p.trim()).filter(Boolean);
    return findAll(this, (node) => node !== this && parts.some((p) => node.matches?.(p)));
  };
  proto.querySelector ??= function querySelector(selector) { return this.querySelectorAll(selector)[0] ?? null; };
  proto.scrollIntoView ??= () => {};
  proto.setSelectionRange ??= () => {};
  proto.setRangeText ??= function setRangeText(text) { this.value = (this.value ?? '') + text; };
  proto.click = function click() {
    if (!this.disabled) {
      this.dispatchEvent({
        type: 'click',
        bubbles: true,
        button: 0,
        target: this,
        currentTarget: this,
        preventDefault() {},
        stopPropagation() {},
      });
    }
  };
  const patchStyle = (node) => {
    node.style.setProperty = function setProperty(k, v) { this[k] = v; };
    node.style.removeProperty = function removeProperty(k) { delete this[k]; };
    return node;
  };
  patchStyle(body);
  patchStyle(docEl);
  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => patchStyle(origCreate(tag));
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  globalThis.window = globalThis;
  globalThis.addEventListener ??= () => {};
  globalThis.removeEventListener ??= () => {};
  globalThis.innerWidth = 1440;
  globalThis.innerHeight = 900;
  globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  globalThis.localStorage = { getItem: () => null, setItem() {} };
  globalThis.CustomEvent ??= class CustomEvent {
    constructor(type, init = {}) {
      this.type = type;
      this.bubbles = Boolean(init.bubbles);
      this.detail = init.detail;
    }
    preventDefault() {}
    stopPropagation() {}
  };
  globalThis.getComputedStyle = () => ({ getPropertyValue: () => '', paddingLeft: '0px', paddingRight: '0px' });
}

setupStudioDom();
const { TimelineEditor } = await import('../../web/h3c_timeline_editor.mjs');
const { Studio } = await import('../../web/h3c_studio.mjs');
const { StoryboardView } = await import('../../web/h3c_storyboard_view.mjs');
const { ContinuitySheetModal } = await import('../../web/h3c_continuity_sheet.mjs');

function makeStudioHarness(initialState, status = null) {
  let stored = JSON.stringify(initialState);
  let studioRef = null;
  let undoSteps = 0;
  const toasts = [];
  const snapshots = [{ text: stored, label: 'Initial', time: Date.now() }];
  let cursor = 0;
  let grouped = false;
  let applying = false;
  const history = {
    get index() { return cursor; },
    entries: () => snapshots,
    canUndo: () => cursor > 0,
    canRedo: () => cursor < snapshots.length - 1,
    endGroup: () => { grouped = false; },
    record: (label = 'Edit') => {
      if (applying) return;
      if (snapshots[cursor]?.text === stored) return;
      if (grouped && cursor > 0) {
        snapshots[cursor] = { text: stored, label, time: Date.now() };
      } else {
        snapshots.splice(cursor + 1);
        snapshots.push({ text: stored, label, time: Date.now() });
        cursor = snapshots.length - 1;
        grouped = true;
      }
    },
    undo: () => {
      if (cursor <= 0) return false;
      cursor -= 1;
      grouped = false;
      applying = true;
      try {
        stored = snapshots[cursor].text;
        host.editor?.load?.();
        studioRef?.refresh();
      } finally {
        applying = false;
      }
      return true;
    },
    redo: () => {
      if (cursor >= snapshots.length - 1) return false;
      cursor += 1;
      grouped = false;
      applying = true;
      try {
        stored = snapshots[cursor].text;
        host.editor?.load?.();
        studioRef?.refresh();
      } finally {
        applying = false;
      }
      return true;
    },
  };
  const host = {
    history,
    read: () => stored,
    write: (text) => {
      stored = text;
      history.record('Edit');
    },
    context: () => 39,
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    viewUrl: (file) => `/view?filename=${encodeURIComponent(file?.filename ?? '')}&type=${file?.type ?? 'output'}`,
    watch: () => ({ running: false }),
    runningBox: () => null,
    title: () => 'Test Storyboard Project',
    changed: () => { studioRef?.refresh(); },
    undoStep: () => {
      undoSteps += 1;
      history.endGroup();
    },
    undo: () => history.undo(),
    redo: () => history.redo(),
    showUndoToast: (msg) => { toasts.push(msg); },
    showStatusToast: (msg) => { toasts.push(msg); },
    story: () => null,
    hasTextGenerator: () => false,
    hasStillImageInput: () => false,
    async queue() {},
  };
  host.editor = new TimelineEditor(host);
  if (status) host.editor.setStatus(status);
  const studio = new Studio();
  studioRef = studio;
  studio.open(host);
  return {
    studio,
    host,
    editor: host.editor,
    history,
    getUndoSteps: () => undoSteps,
    toasts,
    readState: () => JSON.parse(stored),
  };
}

function sampleState() {
  return {
    version: 1,
    prompt: 'Cinematic neo-noir',
    bible: {
      entities: [
        { id: 'ent-mara', kind: 'character', name: 'Mara' },
        { id: 'ent-alley', kind: 'place', name: 'Rainy Alley' },
      ],
    },
    story: {
      beats: [
        { box: 'b1', text: 'Mara steps into the alley.', outdated: false },
        { box: 'b2', text: 'She checks her watch.', outdated: false },
        { box: 'b3', text: 'Rooftop neon skyline.', outdated: false },
      ],
    },
    boxes: [
      { id: 'b1', frames: 73, seed: 11, cut: true, new_scene: true, prompt: 'Mara steps into the rain-slicked alley.', cast: ['ent-mara'], schedule: { place: 'ent-alley', entities: ['ent-mara'] }, memory: 'scene' },
      { id: 'b2', frames: 64, seed: 22, cut: false, prompt: 'Close-up as Mara checks her silver watch.', cast: ['ent-mara'], memory: 'scene' },
      { id: 'b3', frames: 81, seed: 33, cut: true, new_scene: true, prompt: 'Wide aerial over the neon rooftop skyline.', memory: 'scene' },
    ],
  };
}

function sampleStatus() {
  return {
    ok: true,
    boxes: [
      {
        id: 'b1',
        status: 'done',
        first_thumb: { filename: 'b1_first.png', type: 'output', subfolder: '' },
        thumb: { filename: 'b1_last.png', type: 'output', subfolder: '' },
        video: { file: { filename: 'b1.mp4', type: 'output', subfolder: '' } },
      },
      {
        id: 'b2',
        status: 'done',
        first_thumb: { filename: 'b2_first.png', type: 'output', subfolder: '' },
        thumb: { filename: 'b2_last.png', type: 'output', subfolder: '' },
        video: { file: { filename: 'b2.mp4', type: 'output', subfolder: '' } },
      },
      {
        id: 'b3',
        status: 'pending',
      },
    ],
  };
}

test('one-click switching between Compact Timeline, Expanded Timeline, and Storyboard preserves selection, playhead, and Inspector sync', () => {
  setupStudioDom();
  const { studio, editor } = makeStudioHarness(sampleState(), sampleStatus());

  // Select Clip 2 and move playhead to frame 72
  editor.select(1);
  editor.setPlayhead(72);

  // Open Storyboard via workspaceNav tab
  assert.ok(studio.pageButtons.storyboard, 'Storyboard tab must exist in workspaceNav');
  assert.equal(studio.pageButtons.storyboard.id, 'h3cx-tab-storyboard');
  studio.pageButtons.storyboard.click();

  assert.equal(studio.isStoryboardActive(), true);
  assert.equal(studio.storyboardHost.hidden, false);
  assert.equal(studio.player.hidden, true);
  assert.equal(studio.inspector.hidden, false, 'Inspector sidebar stays visible in Storyboard view');
  assert.equal(studio.pageButtons.storyboard.getAttribute('aria-selected'), 'true');
  assert.equal(studio.storyboardTrackBtn.getAttribute('aria-pressed'), 'true');
  assert.equal(editor.selected, 1, 'Selection preserved entering Storyboard');
  assert.equal(editor.playheadFrame, 72, 'Playhead preserved entering Storyboard');

  // Click card 3 inside Storyboard -> syncs selection and Inspector without leaving Storyboard
  const cards = findAll(studio.storyboardView.root, (n) => n.classList?.contains('h3csb-card'));
  assert.equal(cards.length, 3);
  cards[2].click();
  assert.equal(editor.selected, 2);
  assert.equal(studio.isStoryboardActive(), true, 'Selecting a card stays in Storyboard view');
  assert.equal(studio.inspectorTitle.textContent, 'Clip 3');

  // Switch from Storyboard -> Expanded Timeline in one click via expandTrackBtn
  studio.expandTrackBtn.click();
  assert.equal(studio.isTimelineExpanded(), true);
  assert.equal(studio.isStoryboardActive(), false);
  assert.equal(editor.selected, 2, 'Selection preserved switching to Expanded Timeline');

  // Switch from Expanded Timeline -> Storyboard in one click via storyboardTrackBtn
  studio.storyboardTrackBtn.click();
  assert.equal(studio.isStoryboardActive(), true);
  assert.equal(studio.isTimelineExpanded(), false);
  assert.equal(editor.selected, 2, 'Selection preserved switching back to Storyboard');

  // Switch back to Compact Timeline (Viewer) in one click via Viewer tab
  studio.pageButtons.viewer.click();
  assert.equal(studio.isStoryboardActive(), false);
  assert.equal(studio.player.hidden, false);
  assert.equal(editor.selected, 2, 'Selection preserved returning to Compact Timeline');
});

test('Storyboard grid groups shots by scene chapters with thumbnails, timecodes, cast pills, render health, and filters', () => {
  setupStudioDom();
  const { studio } = makeStudioHarness(sampleState(), sampleStatus());
  studio.setStoryboardActive(true);

  const scenes = findAll(studio.storyboardView.root, (n) => n.classList?.contains('h3csb-scene'));
  assert.equal(scenes.length, 2, 'Expected 2 scene chapters (Clips 1-2 in Scene 1, Clip 3 in Scene 2)');
  assert.match(scenes[0].textContent, /Scene 1/);
  assert.match(scenes[1].textContent, /Scene 2/);

  const cards = findAll(studio.storyboardView.root, (n) => n.classList?.contains('h3csb-card'));
  assert.equal(cards.length, 3);

  // Card 1 has incoming + outgoing images, cast pills, timecode, Rendered badge
  const card1Imgs = findAll(cards[0], (n) => n.tagName === 'IMG');
  assert.equal(card1Imgs.length, 2, 'Rendered card displays incoming and outgoing thumbnails');
  assert.match(card1Imgs[0].src, /b1_first\.png/);
  assert.match(card1Imgs[1].src, /b1_last\.png/);
  assert.match(cards[0].textContent, /Clip 1/);
  assert.match(cards[0].textContent, /Mara/);
  assert.match(cards[0].textContent, /Rainy Alley/);
  assert.match(cards[0].textContent, /Rendered/);

  // Card 3 is unrendered -> shows Unrendered badge and fallback cells
  assert.match(cards[2].textContent, /Unrendered/);

  // Filter to Unrendered -> only Clip 3 shown
  studio.storyboardView.filterButtons.unrendered.click();
  const unrenderedCards = findAll(studio.storyboardView.root, (n) => n.classList?.contains('h3csb-card'));
  assert.equal(unrenderedCards.length, 1);
  assert.equal(unrenderedCards[0].dataset.boxId, 'b3');

  // Filter back to All
  studio.storyboardView.filterButtons.all.click();
  assert.equal(findAll(studio.storyboardView.root, (n) => n.classList?.contains('h3csb-card')).length, 3);
});

test('drag-and-drop and keyboard reorder preserve stack-to-Cut safety, reconcile markers, and support Undo/Redo', () => {
  setupStudioDom();
  const state = sampleState();
  // Make Clip 1 a multi-video stack closing on v2, and add a marker on Clip 3
  state.boxes[0].layers = [{ id: 'v2', prompt: 'Alt angle', seed: 99 }];
  state.boxes[0].switch = { cuts: [{ at: 0, to: 'b1' }, { at: 32, to: 'v2' }], sound: 'b1' };
  state.boxes[1].cut = true;
  state.boxes[2].cut = false;
  delete state.boxes[2].new_scene;
  state.markers = [{ id: 'm1', frame: 140, label: 'Beat peak', color: 'amber' }];

  const { studio, editor, history, toasts } = makeStudioHarness(state, sampleStatus());
  studio.setStoryboardActive(true);

  // Keyboard Move Earlier on Clip 3 (index 2 -> index 1): lands right after multi-video stack b1!
  let cards = findAll(studio.storyboardView.root, (n) => n.classList?.contains('h3csb-card'));
  const moveEarlierBtn = findAll(cards[2], (n) => n.classList?.contains('h3csb-move-earlier'))[0];
  moveEarlierBtn.click();

  assert.deepEqual(editor.state.boxes.map((b) => b.id), ['b1', 'b3', 'b2']);
  assert.equal(editor.state.boxes[1].cut, true, 'Continue clip landing after multi-video stack must switch to Cut');
  assert.ok(toasts.some((m) => /Switched clip 2 to Cut/i.test(m)));

  // Undo restores original order
  history.undo();
  assert.deepEqual(editor.state.boxes.map((b) => b.id), ['b1', 'b2', 'b3']);

  // Redo re-applies reorder
  history.redo();
  assert.deepEqual(editor.state.boxes.map((b) => b.id), ['b1', 'b3', 'b2']);

  // Drag-and-drop card 0 (b1) onto slot 2 (b2)
  cards = findAll(studio.storyboardView.root, (n) => n.classList?.contains('h3csb-card'));
  const dt = {
    data: {},
    setData(k, v) { this.data[k] = v; },
    getData(k) { return this.data[k] ?? ''; },
  };
  cards[0].dispatchEvent({ type: 'dragstart', dataTransfer: dt, preventDefault() {} });
  cards[2].dispatchEvent({ type: 'dragover', dataTransfer: dt, preventDefault() {} });
  assert.equal(cards[2].classList.contains('is-drop-target'), true);
  cards[2].dispatchEvent({ type: 'drop', dataTransfer: dt, preventDefault() {} });
  cards[0].dispatchEvent({ type: 'dragend', preventDefault() {} });

  assert.deepEqual(editor.state.boxes.map((b) => b.id), ['b3', 'b2', 'b1']);
});

test('inline prompt editing and join-mode selection update timeline state, mark downstream outdated, and sync Inspector', () => {
  setupStudioDom();
  const { studio, editor } = makeStudioHarness(sampleState(), sampleStatus());
  studio.setStoryboardActive(true);

  let cards = findAll(studio.storyboardView.root, (n) => n.classList?.contains('h3csb-card'));
  const promptEl = findAll(cards[0], (n) => n.classList?.contains('h3csb-prompt-input'))[0];
  assert.ok(promptEl);
  promptEl.focus();
  promptEl.value = 'Mara walks slowly through neon rain.';
  promptEl.dispatchEvent({ type: 'change', target: promptEl });
  promptEl.blur();

  assert.equal(editor.state.boxes[0].prompt, 'Mara walks slowly through neon rain.');
  assert.equal(editor.promptEl.value, 'Mara walks slowly through neon rain.', 'Inspector prompt reflects edit immediately');
  assert.equal(editor.state.boxes[1].story_outdated, true, 'Downstream clip in same scene marked outdated');

  // Switch Clip 2 join mode from Continue -> Cut
  cards = findAll(studio.storyboardView.root, (n) => n.classList?.contains('h3csb-card'));
  const joinSelect = findAll(cards[1], (n) => n.classList?.contains('h3csb-join-select'))[0];
  assert.equal(joinSelect.value, 'continue');
  joinSelect.value = 'cut';
  joinSelect.dispatchEvent({ type: 'change', target: joinSelect });

  assert.equal(editor.state.boxes[1].cut, true);
  assert.equal(editor.state.boxes[1].new_scene, undefined);

  // Switch Clip 2 join mode to New Scene
  cards = findAll(studio.storyboardView.root, (n) => n.classList?.contains('h3csb-card'));
  const joinSelect2 = findAll(cards[1], (n) => n.classList?.contains('h3csb-join-select'))[0];
  joinSelect2.value = 'new_scene';
  joinSelect2.dispatchEvent({ type: 'change', target: joinSelect2 });

  assert.equal(editor.state.boxes[1].cut, true);
  assert.equal(editor.state.boxes[1].new_scene, true);
});

test('structured prompt_spec clips show indicator, avoid silent flattening, and require confirmation before detaching', async () => {
  setupStudioDom();
  const state = sampleState();
  state.boxes[0].prompt_spec = {
    version: 1,
    summary: 'Mara enters the rainy alley',
    shots: [{ id: 's1', description: 'Medium tracking shot of Mara.' }],
  };
  const { studio, editor } = makeStudioHarness(state, sampleStatus());
  let confirmResult = false;
  let confirmCalls = 0;
  studio.storyboardView._confirmFlatten = async () => {
    confirmCalls += 1;
    return confirmResult;
  };
  studio.setStoryboardActive(true);

  const cards = findAll(studio.storyboardView.root, (n) => n.classList?.contains('h3csb-card'));
  // Card 1 must NOT render raw prompt textarea while prompt_spec is active
  assert.equal(findAll(cards[0], (n) => n.classList?.contains('h3csb-prompt-input')).length, 0);
  assert.ok(findAll(cards[0], (n) => n.classList?.contains('h3csb-badge-structured')).length === 1);

  // Cancel flatten -> prompt_spec remains intact
  const flattenBtn = findAll(cards[0], (n) => n.classList?.contains('h3csb-flatten-structured'))[0];
  await studio.storyboardView.requestFlattenPromptSpec(0, flattenBtn);
  assert.equal(confirmCalls, 1);
  assert.ok(editor.state.boxes[0].prompt_spec, 'Cancelling confirmation must preserve prompt_spec');

  // Confirm flatten -> detaches prompt_spec to raw prompt text
  confirmResult = true;
  await studio.storyboardView.requestFlattenPromptSpec(0, flattenBtn);
  assert.equal(confirmCalls, 2);
  assert.equal(editor.state.boxes[0].prompt_spec, undefined, 'Confirming flatten detaches prompt_spec');
  assert.ok(editor.state.boxes[0].prompt.length > 0, 'Flattened prompt retains compiled text');
  const updatedCard0 = findAll(studio.storyboardView.root, (n) => n.classList?.contains('h3csb-card'))[0];
  assert.equal(findAll(updatedCard0, (n) => n.classList?.contains('h3csb-prompt-input')).length, 1);
});

test('per-card Add After, Duplicate, and Delete work for both single-track and multi-track timelines', () => {
  setupStudioDom();
  // Single-track
  const single = makeStudioHarness(sampleState(), sampleStatus());
  single.studio.setStoryboardActive(true);

  // Add After Clip 1 -> inserts at index 1
  let cards = findAll(single.studio.storyboardView.root, (n) => n.classList?.contains('h3csb-card'));
  findAll(cards[0], (n) => n.classList?.contains('h3csb-add-after'))[0].click();
  assert.equal(single.editor.state.boxes.length, 4);
  assert.equal(single.editor.state.boxes[0].id, 'b1');
  assert.equal(single.editor.state.boxes[2].id, 'b2', 'New clip inserted directly after Clip 1');

  // Duplicate Clip 1
  cards = findAll(single.studio.storyboardView.root, (n) => n.classList?.contains('h3csb-card'));
  findAll(cards[0], (n) => n.classList?.contains('h3csb-duplicate'))[0].click();
  assert.equal(single.editor.state.boxes.length, 5);
  assert.equal(single.editor.state.boxes[1].prompt, single.editor.state.boxes[0].prompt);

  // Delete Clip 2 (the duplicate)
  cards = findAll(single.studio.storyboardView.root, (n) => n.classList?.contains('h3csb-card'));
  findAll(cards[1], (n) => n.classList?.contains('h3csb-delete'))[0].click();
  assert.equal(single.editor.state.boxes.length, 4);

  // Multi-track (timeline-tracks-1)
  const trackState = {
    version: 1,
    requires: ['timeline-tracks-1'],
    tracks: [{ id: 'v1', type: 'video', name: 'Video 1' }],
    boxes: [
      { id: 't1', track: 'v1', start: 0, frames: 73, seed: 1, cut: true, prompt: 'Track shot 1' },
      { id: 't2', track: 'v1', start: 73, frames: 68, seed: 2, cut: false, prompt: 'Track shot 2' },
    ],
  };
  const multi = makeStudioHarness(trackState);
  multi.studio.setStoryboardActive(true);

  cards = findAll(multi.studio.storyboardView.root, (n) => n.classList?.contains('h3csb-card'));
  findAll(cards[0], (n) => n.classList?.contains('h3csb-add-after'))[0].click();
  assert.equal(multi.editor.state.boxes.length, 3, 'Multi-track Add After adds a clip');

  cards = findAll(multi.studio.storyboardView.root, (n) => n.classList?.contains('h3csb-card'));
  findAll(cards[0], (n) => n.classList?.contains('h3csb-duplicate'))[0].click();
  assert.equal(multi.editor.state.boxes.length, 4, 'Multi-track Duplicate duplicates the clip');

  cards = findAll(multi.studio.storyboardView.root, (n) => n.classList?.contains('h3csb-card'));
  findAll(cards[0], (n) => n.classList?.contains('h3csb-delete'))[0].click();
  assert.equal(multi.editor.state.boxes.length, 3, 'Multi-track Delete removes the clip');
});

test('inline video playback respects trim, speed, and reverse, and stops cleanly when switching cards or leaving Storyboard', () => {
  setupStudioDom();
  const state = sampleState();
  state.boxes[0].trim_in = 12;
  state.boxes[0].trim_out = 60;
  state.boxes[0].speed = 1.5;
  state.boxes[1].reverse = true;
  state.boxes[1].speed = 0.75;

  const { studio } = makeStudioHarness(state, sampleStatus());
  studio.setStoryboardActive(true);

  const cards = findAll(studio.storyboardView.root, (n) => n.classList?.contains('h3csb-card'));
  const playBtn0 = findAll(cards[0], (n) => n.classList?.contains('h3csb-play-btn'))[0];
  const playBtn1 = findAll(cards[1], (n) => n.classList?.contains('h3csb-play-btn'))[0];
  assert.ok(playBtn0, 'Rendered clip 1 has Play button');
  assert.ok(playBtn1, 'Rendered clip 2 has Play button');
  assert.equal(findAll(cards[2], (n) => n.classList?.contains('h3csb-play-btn')).length, 0, 'Unrendered clip has no Play button');

  // Click Play on Card 1 (trimmed + 1.5x speed)
  playBtn0.click();
  const vid0 = studio.storyboardView._inlineVideoEl;
  assert.ok(vid0, 'Inline <video> element created');
  assert.match(vid0.src, /b1\.mp4/);
  assert.equal(vid0.playbackRate, 1.5);
  assert.equal(vid0.loop, false, 'Trimmed clip handles looping via timeupdate/ended rather than native full loop');
  assert.equal(cards[0].classList.contains('is-playing'), true);

  // Trigger timeupdate past trimOutSec (60 / 24 = 2.5s) -> seeks back to trimInSec (12 / 24 = 0.5s)
  vid0.currentTime = 2.6;
  vid0.dispatchEvent({ type: 'timeupdate' });
  assert.equal(vid0.currentTime, 0.5);

  // Click Play on Card 2 (reversed + 0.75x) -> stops Card 1 cleanly and starts reverse stepper
  playBtn1.click();
  assert.equal(cards[0].classList.contains('is-playing'), false);
  assert.equal(cards[1].classList.contains('is-playing'), true);
  assert.ok(studio.storyboardView._inlineReverseStepper, 'Reversed clip uses createReverseVideoStepper');
  assert.match(studio.storyboardView._inlineVideoEl.src, /b2\.mp4/);

  // Leaving Storyboard stops playback cleanly
  studio.backToViewer();
  assert.equal(studio.storyboardView._inlineVideoEl, null);
  assert.equal(studio.storyboardView._inlineReverseStepper, null);
  assert.equal(studio.storyboardView._playingBoxId, null);
});

test('read-only and promptDraftsReady guards block all Storyboard card mutations', () => {
  setupStudioDom();
  const base = sampleState();
  base.boxes[0].color = '#4EA1F3';
  base.boxes[1].color = '#4FD1C5';
  const roState = { ...base, requires: ['future-unknown-feature-99'] };
  const { studio, editor } = makeStudioHarness(roState, sampleStatus());
  studio.setStoryboardActive(true);

  assert.equal(studio.storyboardView.lockBannerEl.hidden, false);
  assert.equal(studio.storyboardView.addClipBtn.disabled, true);
  const cards = findAll(studio.storyboardView.root, (n) => n.classList?.contains('h3csb-card'));
  assert.equal(cards[0].draggable, false);
  assert.equal(findAll(cards[0], (n) => n.classList?.contains('h3csb-prompt-input'))[0].disabled, true);
  assert.equal(findAll(cards[1], (n) => n.classList?.contains('h3csb-join-select'))[0].disabled, true);
  assert.equal(findAll(cards[0], (n) => n.classList?.contains('h3csb-delete'))[0].disabled, true);
  assert.equal(studio.storyboardView.deleteClip(0), false);
  assert.equal(editor.state.boxes.length, 3);

  // Read-only timelines still allow color filtering and preview playback
  const playBtn0 = findAll(cards[0], (n) => n.classList?.contains('h3csb-play-btn'))[0];
  assert.equal(playBtn0.disabled, false, 'Play button remains enabled in read-only mode');
  playBtn0.click();
  assert.ok(studio.storyboardView._inlineVideoEl, 'Preview playback works in read-only mode');
  studio.storyboardView.stopInlineVideo();
  studio.storyboardView.colorFilterButtons['#4EA1F3'].click();
  assert.equal(findAll(studio.storyboardView.root, (n) => n.classList?.contains('h3csb-card')).length, 1, 'Color filtering works in read-only mode');
  studio.storyboardView.clearFilters();

  // Active render / draft lock (promptDraftsReady === false)
  const normal = makeStudioHarness(sampleState(), sampleStatus());
  normal.editor.promptDraftsReady = () => false;
  normal.studio.setStoryboardActive(true);
  assert.equal(normal.studio.storyboardView.lockBannerEl.hidden, false);
  assert.equal(normal.studio.storyboardView.addClipBtn.disabled, true);
  assert.equal(normal.studio.storyboardView.duplicateClip(0), false);
  assert.equal(normal.editor.state.boxes.length, 3);
});

test('clip color accents, dynamic color filters, disabled state, and track badges match timeline parity', () => {
  setupStudioDom();
  const state = {
    version: 1,
    requires: ['timeline-tracks-1'],
    tracks: [
      { id: 'v1', type: 'video', name: 'Video 1' },
      { id: 'v2', type: 'video', name: 'Video 2' },
    ],
    boxes: [
      { id: 'c1', track: 'v1', start: 0, frames: 48, exact: true, seed: 1, cut: true, new_scene: true, color: '#4EA1F3', prompt: 'Blue establishing shot.' },
      { id: 'c2', track: 'v2', start: 48, frames: 72, exact: true, seed: 2, cut: false, color: '#4FD1C5', prompt: 'Cyan insert shot.' },
      { id: 'c3', track: 'v1', start: 120, frames: 48, exact: true, seed: 3, cut: false, color: '#F0C674', disabled: true, prompt: 'Yellow disabled take.' },
    ],
  };
  const { studio } = makeStudioHarness(state, sampleStatus());
  studio.setStoryboardActive(true);

  const sb = studio.storyboardView;
  // Color filter chips show only colors used in the sequence (Blue, Cyan, Yellow)
  assert.equal(sb.colorFilterGroup.hidden, false);
  const colorChips = findAll(sb.colorFilterGroup, (n) => n.classList?.contains('h3csb-color-chip'));
  assert.equal(colorChips.length, 3);
  assert.deepEqual(colorChips.map((c) => c.dataset.clipColor), ['#4EA1F3', '#4FD1C5', '#F0C674']);

  let cards = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
  assert.equal(cards.length, 3);

  // Card 1: Blue accent, V1 track badge, two-row header with timecode on row 2
  assert.equal(cards[0].dataset.clipColor, '#4EA1F3');
  assert.equal(cards[0].dataset.clipColorName, 'Blue');
  assert.equal(cards[0].style['--h3c-clip-color'], '#4EA1F3');
  assert.equal(cards[0].dataset.track, 'V1');
  assert.match(cards[0].getAttribute('aria-label') ?? '', /Clip 1.*V1.*Blue/);
  const card0Track = findAll(cards[0], (n) => n.classList?.contains('h3csb-badge-track'))[0];
  assert.equal(card0Track?.textContent, 'V1');
  const card0Meta = findAll(cards[0], (n) => n.classList?.contains('h3csb-card-meta'))[0];
  assert.ok(card0Meta, 'Two-row card header has dedicated .h3csb-card-meta row');
  assert.match(card0Meta.textContent, /00:00:00:00 · 2\.00s/);

  // Card 2: Cyan accent, V2 track badge
  assert.equal(cards[1].dataset.clipColor, '#4FD1C5');
  assert.equal(cards[1].dataset.track, 'V2');
  assert.equal(findAll(cards[1], (n) => n.classList?.contains('h3csb-badge-track'))[0]?.textContent, 'V2');

  // Card 3: Disabled styling, Disabled badge, and (disabled) in aria-label
  assert.equal(cards[2].classList.contains('is-disabled'), true);
  assert.equal(cards[2].dataset.disabled, '1');
  assert.equal(findAll(cards[2], (n) => n.classList?.contains('h3csb-badge-disabled'))[0]?.textContent, 'Disabled');
  assert.match(cards[2].getAttribute('aria-label') ?? '', /\(disabled\)/);

  // Filter by Cyan color chip -> only Clip 2 shown
  colorChips[1].click();
  assert.equal(sb.colorFilter, '#4FD1C5');
  cards = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
  assert.equal(cards.length, 1);
  assert.equal(cards[0].dataset.boxId, 'c2');

  // Clicking active color chip again clears color filter
  sb.colorFilterButtons['#4FD1C5'].click();
  assert.equal(sb.colorFilter, '');
  assert.equal(findAll(sb.root, (n) => n.classList?.contains('h3csb-card')).length, 3);

  // Filter by Disabled status chip -> only Clip 3 shown
  sb.filterButtons.disabled.click();
  cards = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
  assert.equal(cards.length, 1);
  assert.equal(cards[0].dataset.boxId, 'c3');

  // Back to All
  sb.filterButtons.all.click();
  assert.equal(findAll(sb.root, (n) => n.classList?.contains('h3csb-card')).length, 3);
});

test('Play button sits in card control bar (not thumbnail stage) and inline video error restores stills with working Retry', () => {
  setupStudioDom();
  const state = sampleState();
  state.boxes[0].color = '#4EA1F3';
  const { studio } = makeStudioHarness(state, sampleStatus());
  studio.setStoryboardActive(true);

  const cards = findAll(studio.storyboardView.root, (n) => n.classList?.contains('h3csb-card'));
  const stage0 = findAll(cards[0], (n) => n.classList?.contains('h3csb-stage'))[0];
  const controls0 = findAll(cards[0], (n) => n.classList?.contains('h3csb-card-controls'))[0];
  const playInStage = findAll(stage0, (n) => n.classList?.contains('h3csb-play-btn'));
  const playInControls = findAll(controls0, (n) => n.classList?.contains('h3csb-play-btn'));
  assert.equal(playInStage.length, 0, 'Play button must not float inside thumbnail stage');
  assert.equal(playInControls.length, 1, 'Play button must live inside card control bar');

  // Start playback then trigger media error event
  const playBtn = playInControls[0];
  playBtn.click();
  const vid = studio.storyboardView._inlineVideoEl;
  assert.ok(vid, 'Inline video created on Play click');
  assert.equal(cards[0].classList.contains('is-playing'), true);
  assert.match(playBtn.textContent, /Stop/);

  vid.dispatchEvent({ type: 'error' });
  assert.equal(cards[0].classList.contains('is-playing'), false, 'Error removes .is-playing');
  assert.equal(studio.storyboardView._inlineVideoEl, null, 'Error cleans up inline video element');
  assert.match(playBtn.textContent, /Play/, 'Error resets button label to Play');
  assert.equal(playBtn.getAttribute('aria-pressed'), 'false');
  assert.equal(findAll(stage0, (n) => n.classList?.contains('h3csb-frames')).length, 1, 'Boundary stills remain restored');

  const errBanner = findAll(stage0, (n) => n.classList?.contains('h3csb-video-error'))[0];
  assert.ok(errBanner, 'Inline error banner is displayed');
  assert.equal(errBanner.getAttribute('role'), 'alert');
  const retryBtn = findAll(errBanner, (n) => n.classList?.contains('h3csb-video-retry'))[0];
  assert.ok(retryBtn, 'Retry button is present inside error banner');

  // Clicking Retry clears error banner and restarts inline video playback
  retryBtn.click();
  assert.equal(findAll(stage0, (n) => n.classList?.contains('h3csb-video-error')).length, 0, 'Retry removes error banner');
  assert.ok(studio.storyboardView._inlineVideoEl, 'Retry creates new inline video');
  assert.equal(cards[0].classList.contains('is-playing'), true);
});

test('mobile Storyboard navigation appears in More drawer, avoids highlighting Viewer, and exits via Back to Viewer', () => {
  setupStudioDom();
  const { studio } = makeStudioHarness(sampleState(), sampleStatus());
  studio.mobileMedia.matches = true;
  studio.renderMobile();

  // Storyboard entry exists in mobileMore drawer
  const moreBtns = findAll(studio.mobileMore, (n) => n.tagName === 'BUTTON');
  const sbMoreBtn = moreBtns.find((b) => b.textContent === 'Storyboard');
  assert.ok(sbMoreBtn, 'Storyboard button must appear in mobile More drawer');

  // Clicking Storyboard from More activates Storyboard and sets mobilePage to storyboard (not viewer)
  sbMoreBtn.click();
  assert.equal(studio.isStoryboardActive(), true);
  assert.equal(studio.mobilePage, 'storyboard');
  assert.equal(studio.root.dataset.mobilePage, 'storyboard');
  assert.equal(studio.mobileButtons.viewer.getAttribute('aria-pressed'), 'false', 'Viewer must not be highlighted while Storyboard is active');
  assert.equal(studio.mobileButtons.more.getAttribute('aria-pressed'), 'true');
  assert.equal(studio.storyboardView.backToViewerBtn.hidden, false, 'Back to Viewer pill is visible on mobile');

  // Clicking a card on mobile Storyboard stays in Storyboard without ejecting to Clip tab
  const cards = findAll(studio.storyboardView.root, (n) => n.classList?.contains('h3csb-card'));
  cards[1].click();
  assert.equal(studio.mobilePage, 'storyboard');
  assert.equal(studio.isStoryboardActive(), true);

  // Clicking Back to Viewer exits Storyboard and returns to Viewer
  studio.storyboardView.backToViewerBtn.click();
  assert.equal(studio.isStoryboardActive(), false);
  assert.equal(studio.mobilePage, 'viewer');
  assert.equal(studio.mobileButtons.viewer.getAttribute('aria-pressed'), 'true');
});

test('card DOM identity and aria-current transfer cleanly on unselected card click and Play click', () => {
  setupStudioDom();
  const { studio, editor } = makeStudioHarness(sampleState(), sampleStatus());
  studio.setStoryboardActive(true);

  const cards = findAll(studio.storyboardView.root, (n) => n.classList?.contains('h3csb-card'));
  assert.equal(cards[0].getAttribute('aria-current'), 'true');
  assert.equal(cards[1].getAttribute('aria-current'), null);

  // Clicking unselected card 1 preserves DOM identity and transfers aria-current + .is-selected
  cards[1].click();
  assert.equal(cards[1].isConnected, true, 'Unselected card remains connected in DOM on click');
  assert.equal(cards[0].isConnected, true, 'Previously selected card remains connected in DOM');
  assert.equal(editor.selected, 1);
  assert.equal(cards[0].classList.contains('is-selected'), false);
  assert.equal(cards[0].getAttribute('aria-current'), null);
  assert.equal(cards[1].classList.contains('is-selected'), true);
  assert.equal(cards[1].getAttribute('aria-current'), 'true');

  // Clicking Play on unselected card 0 preserves card DOM identity, transfers aria-current, and starts playback
  const playBtn0 = findAll(cards[0], (n) => n.classList?.contains('h3csb-play-btn'))[0];
  playBtn0.click();
  assert.equal(cards[0].isConnected, true, 'Card remains connected in DOM when clicking Play on unselected card');
  assert.equal(editor.selected, 0);
  assert.equal(cards[0].getAttribute('aria-current'), 'true');
  assert.equal(cards[1].getAttribute('aria-current'), null);
  assert.equal(cards[0].classList.contains('is-playing'), true);
  assert.ok(studio.storyboardView._inlineVideoEl, 'Inline video starts playing on unselected card');
});

test('combined status+color empty state, clearFilters(), auto-clearing removed colorFilter, and single-track vs V1+1 track badges', () => {
  setupStudioDom();
  // Single-track unstacked sequence hides track badges
  const singleState = sampleState();
  singleState.boxes[0].color = '#4EA1F3';
  singleState.boxes[1].color = '#4FD1C5';
  singleState.boxes[2].disabled = true;
  const { studio, editor } = makeStudioHarness(singleState, sampleStatus());
  studio.setStoryboardActive(true);
  const sb = studio.storyboardView;

  let cards = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
  assert.equal(findAll(sb.root, (n) => n.classList?.contains('h3csb-badge-track')).length, 0, 'Single-track unstacked sequence hides track badges');

  // Combined status (disabled) + color (#4EA1F3) yields empty state; clicking Show all shots clears both filters
  sb.filterButtons.disabled.click();
  sb.colorFilterButtons['#4EA1F3'].click();
  assert.equal(findAll(sb.root, (n) => n.classList?.contains('h3csb-card')).length, 0);
  const emptyBox = findAll(sb.root, (n) => n.classList?.contains('h3csb-empty'))[0];
  assert.ok(emptyBox, 'Combined status+color mismatch renders empty state');
  const resetBtn = findAll(emptyBox, (n) => n.tagName === 'BUTTON')[0];
  assert.ok(resetBtn, 'Empty state provides Show all shots button');
  resetBtn.click();
  assert.equal(sb.filter, 'all');
  assert.equal(sb.colorFilter, '');
  assert.equal(findAll(sb.root, (n) => n.classList?.contains('h3csb-card')).length, 3);

  // Removing the active colorFilter's color from boxes auto-clears colorFilter on re-render
  sb.colorFilterButtons['#4FD1C5'].click();
  assert.equal(sb.colorFilter, '#4FD1C5');
  assert.equal(findAll(sb.root, (n) => n.classList?.contains('h3csb-card')).length, 1);
  delete editor.state.boxes[1].color;
  sb.render();
  assert.equal(sb.colorFilter, '', 'Removed colorFilter is auto-cleared on render');
  assert.equal(findAll(sb.root, (n) => n.classList?.contains('h3csb-card')).length, 3);

  // Adding a stacked video layer shows V1+1 track badge on that clip and V1 on siblings
  editor.state.boxes[0].layers = [{ id: 'L1', mode: 'replace', start: 0, end: 24, file: { filename: 'layer1.mp4', type: 'output' } }];
  sb.render();
  cards = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
  assert.equal(cards[0].dataset.track, 'V1+1');
  assert.equal(findAll(cards[0], (n) => n.classList?.contains('h3csb-badge-track'))[0]?.textContent, 'V1+1');
  assert.equal(cards[1].dataset.track, 'V1');
  assert.equal(findAll(cards[1], (n) => n.classList?.contains('h3csb-badge-track'))[0]?.textContent, 'V1');
});

test('inline video error clears on re-render, blocks hover re-entry, and stopInlineVideo suppresses synchronous load() errors', () => {
  setupStudioDom();
  const { studio } = makeStudioHarness(sampleState(), sampleStatus());
  studio.setStoryboardActive(true);
  const sb = studio.storyboardView;

  let cards = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
  let stage0 = findAll(cards[0], (n) => n.classList?.contains('h3csb-stage'))[0];
  let playBtn0 = findAll(cards[0], (n) => n.classList?.contains('h3csb-play-btn'))[0];

  // Start playback and verify stopInlineVideo() suppresses synchronous load() error events without recursion or error banner
  playBtn0.click();
  const vid = sb._inlineVideoEl;
  assert.ok(vid);
  let loadCalls = 0;
  vid.load = () => {
    loadCalls += 1;
    vid.dispatchEvent({ type: 'error' });
  };
  sb.stopInlineVideo();
  assert.equal(loadCalls, 1, 'load() ran once without recursion');
  assert.equal(sb._inlineVideoEl, null);
  assert.equal(findAll(stage0, (n) => n.classList?.contains('h3csb-video-error')).length, 0, 'Synchronous load() error during stopInlineVideo does not flash error banner');

  // Trigger a genuine playback error -> hover must skip active error cards
  playBtn0.click();
  sb._inlineVideoEl.dispatchEvent({ type: 'error' });
  assert.equal(findAll(stage0, (n) => n.classList?.contains('h3csb-video-error')).length, 1);
  stage0.dispatchEvent({ type: 'mouseenter' });
  assert.equal(sb._hoverTimer, null, 'Hover skips cards with an active inline video error banner');
  assert.equal(sb._inlineVideoEl, null);

  // Re-render (e.g., take change or status refresh) clears stale error banner cleanly
  sb.render();
  cards = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
  stage0 = findAll(cards[0], (n) => n.classList?.contains('h3csb-stage'))[0];
  assert.equal(findAll(stage0, (n) => n.classList?.contains('h3csb-video-error')).length, 0, 'Stale error banner clears on re-render');
});

test('mobile Storyboard backToViewer refreshes stale Viewer, tab switch stops inline video, and Live PiP / Timeline toggle stay synced', () => {
  setupStudioDom();
  const { studio } = makeStudioHarness(sampleState(), sampleStatus());
  studio.mobileMedia.matches = true;
  studio.renderMobile();

  // Open Storyboard on mobile and start inline video
  studio.setStoryboardActive(true);
  assert.equal(studio.mobilePage, 'storyboard');
  const cards = findAll(studio.storyboardView.root, (n) => n.classList?.contains('h3csb-card'));
  const playBtn0 = findAll(cards[0], (n) => n.classList?.contains('h3csb-play-btn'))[0];
  playBtn0.click();
  assert.ok(studio.storyboardView._inlineVideoEl, 'Inline video active in mobile Storyboard');

  // Switching mobile tab away from Storyboard stops inline video/audio immediately
  studio.setMobilePage('timeline');
  assert.equal(studio.mobilePage, 'timeline');
  assert.equal(studio.storyboardView._inlineVideoEl, null, 'Switching mobile tab away from Storyboard stops inline video');

  // Timeline toolbar Storyboard toggle opens Storyboard when on another mobile tab
  studio.storyboardTrackBtn.click();
  assert.equal(studio.isStoryboardActive(), true);
  assert.equal(studio.mobilePage, 'storyboard');

  // Exiting Storyboard via backToViewer() calls studio.refresh() so Viewer is not left stale
  studio._playerDirty = true;
  let refreshCount = 0;
  const origRefresh = studio.refresh.bind(studio);
  studio.refresh = (...args) => {
    refreshCount += 1;
    return origRefresh(...args);
  };
  studio.storyboardView.backToViewerBtn.click();
  assert.equal(studio.isStoryboardActive(), false);
  assert.equal(studio.mobilePage, 'viewer');
  assert.ok(refreshCount >= 1, 'backToViewer() refreshes Viewer when exiting Storyboard');
  assert.equal(studio._playerDirty, false, 'Viewer dirty flag is cleared after backToViewer() refresh');

  // Live PiP jump exits Storyboard cleanly
  studio.setStoryboardActive(true);
  assert.equal(studio.isStoryboardActive(), true);
  studio._jumpLivePipToViewer();
  assert.equal(studio.isStoryboardActive(), false, 'Live PiP jump exits Storyboard');
  assert.equal(studio.mobilePage, 'viewer');
});

test('Storyboard card color swatch popover assigns/clears via editor.setClipsColor with undo/redo, multi-color filters, and lock guards', () => {
  setupStudioDom();
  const state = sampleState();
  state.boxes[0].color = '#4EA1F3'; // Blue
  state.boxes[1].color = '#E0605A'; // Red
  // box[2] unlabeled
  const { studio, editor, history, getUndoSteps } = makeStudioHarness(state, sampleStatus());
  studio.setStoryboardActive(true);
  const sb = studio.storyboardView;

  // 1. Multi-color filtering: Blue + Red shows both c1 and c2, plus Clear button
  assert.equal(sb.colorFilterGroup.hidden, false);
  sb.colorFilterButtons['#4EA1F3'].click();
  assert.equal(findAll(sb.root, (n) => n.classList?.contains('h3csb-card')).length, 1);
  sb.colorFilterButtons['#E0605A'].click();
  let cards = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
  assert.equal(cards.length, 2, 'Multi-color filter shows shots matching Blue OR Red');
  assert.deepEqual(cards.map((c) => c.dataset.boxId), ['b1', 'b2']);
  assert.equal(sb.colorFilterButtons['#4EA1F3'].getAttribute('aria-pressed'), 'true');
  assert.equal(sb.colorFilterButtons['#E0605A'].getAttribute('aria-pressed'), 'true');

  // Header Clear button clears color filters
  const clearColorBtn = findAll(sb.colorFilterGroup, (n) => n.dataset?.action === 'clear-color-filters')[0];
  assert.ok(clearColorBtn, 'Clear button appears when one or more color filters are active');
  clearColorBtn.click();
  assert.equal(sb.colorFilters.size, 0);
  cards = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
  assert.equal(cards.length, 3);

  // 2. Card color swatch trigger tooltip & aria-label
  const trigger0 = findAll(cards[0], (n) => n.classList?.contains('h3csb-color-trigger'))[0];
  const trigger2 = findAll(cards[2], (n) => n.classList?.contains('h3csb-color-trigger'))[0];
  assert.ok(trigger0 && trigger2, 'Every card header renders a color swatch trigger button');
  assert.match(trigger0.getAttribute('aria-label') ?? '', /Blue/);
  assert.match(trigger0.title ?? '', /Blue/);
  assert.equal(trigger0.classList.contains('has-color'), true);
  assert.equal(trigger2.classList.contains('has-color'), false);

  // 3. Clicking trigger opens anchored popover with all 8 preset swatches + Clear
  trigger0.click();
  const pop = findAll(sb.root, (n) => n.classList?.contains('h3csb-color-popover'))[0];
  assert.ok(pop, 'Anchored color popover mounts on Storyboard root');
  assert.equal(pop.dataset.colorPopover, 'b1');
  const swatches = findAll(pop, (n) => n.classList?.contains('h3csb-color-swatch'));
  assert.equal(swatches.length, 8, 'Popover renders all 8 preset swatches');
  const blueSwatch = swatches.find((s) => s.dataset.clipColor === '#4EA1F3');
  const greenSwatch = swatches.find((s) => s.dataset.clipColor === '#52C48A');
  assert.equal(blueSwatch.getAttribute('aria-pressed'), 'true');
  assert.equal(greenSwatch.getAttribute('aria-pressed'), 'false');

  // Escape dismisses popover cleanly
  pop.dispatchEvent({ type: 'keydown', key: 'Escape', preventDefault() {}, stopPropagation() {} });
  assert.equal(findAll(sb.root, (n) => n.classList?.contains('h3csb-color-popover')).length, 0, 'Escape closes color popover');

  // 4. Selecting Green swatch calls editor.setClipsColor, updates card, supports Undo/Redo, and never marks outdated
  const undoBefore = getUndoSteps();
  trigger0.click();
  const greenBtn = findAll(sb._colorPopoverEl, (n) => n.dataset?.clipColor === '#52C48A')[0];
  greenBtn.click();
  assert.equal(editor.state.boxes[0].color, '#52C48A', 'Selecting Green updates box.color');
  assert.equal(editor.state.boxes[0].outdated, undefined, 'Color edit never marks clip outdated');
  assert.ok(getUndoSteps() > undoBefore, 'Color edit records undo step');
  assert.equal(sb._colorPopoverEl, null, 'Popover closes after selecting swatch');

  // Undo reverts to Blue and Redo restores Green
  history.undo();
  assert.equal(editor.state.boxes[0].color, '#4EA1F3', 'Undo restores previous Blue clip color');
  history.redo();
  assert.equal(editor.state.boxes[0].color, '#52C48A', 'Redo restores Green clip color');

  cards = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
  assert.equal(cards[0].dataset.clipColor, '#52C48A');
  assert.equal(cards[0].dataset.clipColorName, 'Green');

  // Clear color via popover
  const trigger0After = findAll(cards[0], (n) => n.classList?.contains('h3csb-color-trigger'))[0];
  trigger0After.click();
  const clearPopBtn = findAll(sb._colorPopoverEl, (n) => n.dataset?.action === 'clear-clip-color')[0];
  assert.ok(clearPopBtn && !clearPopBtn.disabled);
  clearPopBtn.click();
  assert.equal(editor.state.boxes[0].color, undefined, 'Clear removes box.color');
  cards = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
  assert.equal(cards[0].dataset.clipColor, undefined);

  // 5. Read-only & promptDraftsReady() === false disable card color trigger while keeping color filter chips usable
  const roState = sampleState();
  roState.requires = ['future-unsupported-feature-99'];
  roState.boxes[0].color = '#4EA1F3';
  const ro = makeStudioHarness(roState, sampleStatus());
  ro.studio.setStoryboardActive(true);
  const roCards = findAll(ro.studio.storyboardView.root, (n) => n.classList?.contains('h3csb-card'));
  const roTrigger = findAll(roCards[0], (n) => n.classList?.contains('h3csb-color-trigger'))[0];
  assert.equal(roTrigger.disabled, true, 'Read-only disables card color swatch trigger');
  roTrigger.click();
  assert.equal(ro.studio.storyboardView._colorPopoverEl, null, 'Read-only prevents opening color popover');
  assert.equal(ro.studio.storyboardView.colorFilterButtons['#4EA1F3'].disabled, false, 'Read-only keeps color filter chip enabled');

  // promptDraftsReady === false also disables card color trigger
  editor.promptDraftsReady = () => false;
  sb.render();
  const draftLockedCards = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
  assert.equal(findAll(draftLockedCards[0], (n) => n.classList?.contains('h3csb-color-trigger'))[0].disabled, true);

  // 6. Locked track (isBoxOnLockedTrack) disables card color trigger on locked clip while unlocked clip stays editable
  editor.promptDraftsReady = () => true;
  editor.state.tracks = [
    { id: 'v1', type: 'video', name: 'Video 1', locked: true },
    { id: 'v2', type: 'video', name: 'Video 2', locked: false },
  ];
  editor.state.boxes[0].track = 'v1';
  editor.state.boxes[1].track = 'v2';
  editor.state.boxes[0].color = '#4EA1F3';
  sb.render();
  const trackCards = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
  const lockedTrackTrigger = findAll(trackCards[0], (n) => n.classList?.contains('h3csb-color-trigger'))[0];
  const unlockedTrackTrigger = findAll(trackCards[1], (n) => n.classList?.contains('h3csb-color-trigger'))[0];
  assert.equal(lockedTrackTrigger.disabled, true, 'Locked track disables card color swatch trigger');
  assert.equal(unlockedTrackTrigger.disabled, false, 'Unlocked track keeps card color swatch trigger enabled');
  lockedTrackTrigger.click();
  assert.equal(sb._colorPopoverEl, null, 'Locked track prevents opening color popover');
  assert.equal(sb.colorFilterButtons['#4EA1F3'].disabled, false, 'Locked track keeps color filter chip usable');
});

test('Storyboard resetForProject clears filters & popover on project switch, handles scroll/resize/Escape, avoids redundant renders, and falls back focus to titleEl', () => {
  setupStudioDom();
  const state = sampleState();
  state.boxes[0].color = '#4EA1F3'; // Blue
  state.boxes[1].color = '#E0605A'; // Red
  const { studio, editor } = makeStudioHarness(state, sampleStatus());
  const winListeners = new Map();
  const origWinAdd = globalThis.window.addEventListener;
  const origWinRemove = globalThis.window.removeEventListener;
  const origWinDispatch = globalThis.window.dispatchEvent;
  globalThis.window.addEventListener = (type, fn) => {
    if (!winListeners.has(type)) winListeners.set(type, new Set());
    winListeners.get(type).add(fn);
  };
  globalThis.window.removeEventListener = (type, fn) => {
    winListeners.get(type)?.delete(fn);
  };
  globalThis.window.dispatchEvent = (ev) => {
    for (const fn of [...(winListeners.get(ev.type) ?? [])]) fn(ev);
    return true;
  };
  try {
    studio.setStoryboardActive(true);
    const sb = studio.storyboardView;

    // 1. Popover closes on bodyEl scroll and window resize
    let cards = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
    let trigger0 = findAll(cards[0], (n) => n.classList?.contains('h3csb-color-trigger'))[0];
    trigger0.click();
    assert.equal(Boolean(sb._colorPopoverEl), true, 'Popover opens on trigger click');
    sb.bodyEl.dispatchEvent({ type: 'scroll' });
    assert.equal(Boolean(sb._colorPopoverEl), false, 'Scrolling Storyboard body closes color popover');

    trigger0.click();
    assert.equal(Boolean(sb._colorPopoverEl), true, 'Popover re-opens');
    globalThis.window.dispatchEvent({ type: 'resize' });
    assert.equal(Boolean(sb._colorPopoverEl), false, 'Window resize closes color popover');

    // 2. Escape from another Studio.root control closes color popover via Studio.key() instead of closing Studio
    trigger0.click();
    assert.equal(Boolean(sb._colorPopoverEl), true);
    let studioClosed = false;
    const origClose = studio.close.bind(studio);
    studio.close = () => { studioClosed = true; return origClose(); };
    sb.titleEl.focus();
    let stopped = false;
    studio.key({
      key: 'Escape',
      target: sb.titleEl,
      preventDefault() {},
      stopPropagation() { stopped = true; },
    });
    assert.equal(stopped, true);
    assert.equal(Boolean(sb._colorPopoverEl), false, 'Studio.key Escape closes open Storyboard color popover');
    assert.equal(studioClosed, false, 'Studio.key Escape must not close Studio when Storyboard popover was open');
    assert.equal(document.activeElement, trigger0, 'Studio.key Escape restores focus to color trigger');
    studio.close = origClose;

    // 3. _applyClipColor avoids redundant render when editor.setClipsColor triggers Studio refresh,
    //    and falls back focus to titleEl when active color filter hides the edited clip
    sb.setColorFilter('#4EA1F3'); // Filter to Blue only -> only b1 visible
    assert.equal(findAll(sb.root, (n) => n.classList?.contains('h3csb-card')).length, 1);
    let renderCalls = 0;
    const origRender = sb.render.bind(sb);
    sb.render = (...args) => { renderCalls += 1; return origRender(...args); };
    cards = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
    trigger0 = findAll(cards[0], (n) => n.classList?.contains('h3csb-color-trigger'))[0];
    trigger0.click();
    const greenBtn = findAll(sb._colorPopoverEl, (n) => n.dataset?.clipColor === '#52C48A')[0];
    greenBtn.click();
    assert.equal(editor.state.boxes[0].color, '#52C48A');
    assert.equal(renderCalls, 1, 'Applying clip color triggers at most one Storyboard render (no redundant rebuild)');
    sb.render = origRender;
    sb.setColorFilter('');
    editor.setClipsColor([0], '#4EA1F3');
    sb.setColorFilter('#4EA1F3');
    // Add another Blue clip so Blue filter stays active when b1 changes to Red
    editor.setClipsColor([2], '#4EA1F3');
    cards = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
    trigger0 = findAll(cards[0], (n) => n.classList?.contains('h3csb-color-trigger'))[0];
    trigger0.click();
    const redBtn = findAll(sb._colorPopoverEl, (n) => n.dataset?.clipColor === '#E0605A')[0];
    redBtn.click();
    assert.equal(document.activeElement, sb.titleEl, 'Focus falls back to titleEl when active filter hides the edited clip');

    // 4. Studio.onProjectSwitched() calls storyboardView.resetForProject() and clears active filters & popover
    sb.setFilter('flagged');
    sb.setColorFilter('#E0605A');
    assert.equal(sb.filter, 'flagged');
    assert.ok(sb.colorFilters.size >= 1);
    const liveCardsBeforeSwitch = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
    const liveTriggerBeforeSwitch = liveCardsBeforeSwitch[0]
      ? findAll(liveCardsBeforeSwitch[0], (n) => n.classList?.contains('h3csb-color-trigger'))[0]
      : null;
    liveTriggerBeforeSwitch?.click();
    studio.onProjectSwitched();
    assert.equal(sb.filter, 'all', 'Project switch resets Storyboard filter to all');
    assert.equal(sb.colorFilters.size, 0, 'Project switch clears Storyboard colorFilters');
    assert.equal(sb.filterButtons.all.getAttribute('aria-pressed'), 'true');
    assert.equal(sb.filterButtons.flagged.getAttribute('aria-pressed'), 'false');
    assert.equal(Boolean(sb._colorPopoverEl), false, 'Project switch closes any open color popover');
  } finally {
    globalThis.window.addEventListener = origWinAdd;
    globalThis.window.removeEventListener = origWinRemove;
    globalThis.window.dispatchEvent = origWinDispatch;
    studio.root.hidden = true;
    studio.close?.();
  }
});

test('source guardrails: zero innerHTML in h3c_storyboard_view.mjs and ContinuitySheetModal stays intact', () => {
  const src = fs.readFileSync(path.join(ROOT, 'web', 'h3c_storyboard_view.mjs'), 'utf8');
  assert.doesNotMatch(src, /\.innerHTML\s*=/, 'h3c_storyboard_view.mjs must not use innerHTML');
  assert.equal(typeof ContinuitySheetModal, 'function');
  assert.equal(typeof StoryboardView, 'function');
});

test('keyed reconciliation reuses card DOM nodes and keeps inline video playing on unchanged refreshes', () => {
  setupStudioDom();
  const { studio } = makeStudioHarness(sampleState(), sampleStatus());
  studio.setStoryboardActive(true);
  const sb = studio.storyboardView;

  const initialSections = findAll(sb.root, (n) => n.classList?.contains('h3csb-scene'));
  const initialCards = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
  assert.equal(initialCards.length, 3);

  // Start inline video on clip 0
  const playBtn0 = findAll(initialCards[0], (n) => n.classList?.contains('h3csb-play-btn'))[0];
  playBtn0.click();
  const videoEl = sb._inlineVideoEl;
  assert.ok(videoEl, 'Inline video should start playing');
  assert.equal(videoEl.paused, false);
  assert.equal(videoEl.isConnected, true);

  let stopCalls = 0;
  const origStop = sb.stopInlineVideo.bind(sb);
  sb.stopInlineVideo = (...args) => {
    stopCalls += 1;
    return origStop(...args);
  };

  // Simulate repeated 1000 ms Studio refresh ticks on unchanged state
  sb.render();
  sb.render();

  const nextSections = findAll(sb.root, (n) => n.classList?.contains('h3csb-scene'));
  const nextCards = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
  assert.equal(stopCalls, 0, 'stopInlineVideo must not be called when playing clip remains rendered');
  assert.equal(sb._inlineVideoEl, videoEl, 'Playing <video> element must remain the exact same instance');
  assert.equal(videoEl.isConnected, true, 'Playing <video> element must remain attached in DOM');
  assert.equal(videoEl.paused, false, 'Playing <video> element must keep playing');
  assert.equal(nextSections.length, initialSections.length);
  for (let i = 0; i < initialSections.length; i += 1) {
    assert.equal(nextSections[i], initialSections[i], `Scene section ${i} DOM node must be reused`);
  }
  for (let i = 0; i < initialCards.length; i += 1) {
    assert.equal(nextCards[i], initialCards[i], `Card ${i} DOM node must be reused on unchanged render`);
  }
});

test('changing one clip updates only that card while deleting or filtering out the playing clip stops inline video', () => {
  setupStudioDom();
  const { studio, editor } = makeStudioHarness(sampleState(), sampleStatus());
  studio.setStoryboardActive(true);
  const sb = studio.storyboardView;

  const cardsBefore = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
  assert.equal(cardsBefore.length, 3);

  // Start playing clip 0
  const playBtn0 = findAll(cardsBefore[0], (n) => n.classList?.contains('h3csb-play-btn'))[0];
  playBtn0.click();
  const playingVideo = sb._inlineVideoEl;
  assert.ok(playingVideo);

  // Mutate only clip 1's prompt and re-render
  editor.state.boxes[1].prompt = 'Updated shot 2 prompt text';
  sb.render();

  const cardsAfterEdit = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
  assert.equal(cardsAfterEdit[0], cardsBefore[0], 'Unchanged playing card 0 must be reused');
  assert.notEqual(cardsAfterEdit[1], cardsBefore[1], 'Modified card 1 must be re-rendered');
  assert.equal(cardsAfterEdit[2], cardsBefore[2], 'Unchanged sibling card 2 must be reused');
  assert.equal(sb._inlineVideoEl, playingVideo, 'Editing sibling clip must keep playing clip video active');
  assert.equal(playingVideo.isConnected, true);

  // Filtering out the playing clip (clip 0 is rendered, filter='unrendered' hides it) calls stopInlineVideo
  let stopCount = 0;
  const origStop = sb.stopInlineVideo.bind(sb);
  sb.stopInlineVideo = (...args) => {
    stopCount += 1;
    return origStop(...args);
  };
  sb.setFilter('unrendered');
  assert.ok(stopCount >= 1, 'Filtering out the playing clip must call stopInlineVideo');
  assert.equal(sb._inlineVideoEl, null);
  assert.equal(sb._playingBoxId, null);

  // Switch back to All, start playing clip 0 again, then delete clip 0 -> must stopInlineVideo
  sb.setFilter('all');
  const cardsAll = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
  findAll(cardsAll[0], (n) => n.classList?.contains('h3csb-play-btn'))[0].click();
  assert.ok(sb._inlineVideoEl);
  stopCount = 0;
  editor.state.boxes.splice(0, 1);
  sb.render();
  assert.ok(stopCount >= 1, 'Deleting the playing clip must call stopInlineVideo');
  assert.equal(sb._inlineVideoEl, null);
  assert.equal(sb._playingBoxId, null);
});

test('_buildThumbCell sets loading=lazy and decoding=async on rendered thumbnail images', () => {
  setupStudioDom();
  const { studio } = makeStudioHarness(sampleState(), sampleStatus());
  studio.setStoryboardActive(true);
  const imgs = findAll(studio.storyboardView.root, (n) => n.tagName === 'IMG');
  assert.ok(imgs.length >= 2, 'Expected rendered storyboard thumbnail <img> elements');
  for (const img of imgs) {
    assert.equal(img.loading, 'lazy', 'Thumbnail <img> must set loading="lazy"');
    assert.equal(img.decoding, 'async', 'Thumbnail <img> must set decoding="async"');
  }
});

test('video.file.v take-switch, frame-length change, and playing-card rebuild stop stale inline video', () => {
  setupStudioDom();
  const status = sampleStatus();
  status.boxes[0].video = { file: { filename: 'b1.mp4', type: 'output', subfolder: 'h3c', v: 'take1' } };
  const { studio, editor } = makeStudioHarness(sampleState(), status);
  studio.setStoryboardActive(true);
  const sb = studio.storyboardView;

  // 1. Switching take via file.v (same canonical filename) stops stale inline video
  let cards = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
  findAll(cards[0], (n) => n.classList?.contains('h3csb-play-btn'))[0].click();
  assert.ok(sb._inlineVideoEl, 'Inline video starts playing on take1');
  assert.equal(sb._playingBoxId, 'b1');

  status.boxes[0].video = { file: { filename: 'b1.mp4', type: 'output', subfolder: 'h3c', v: 'take2' } };
  sb.render();
  assert.equal(sb._inlineVideoEl, null, 'Updating video.file.v must stop stale inline video');
  assert.equal(sb._playingBoxId, null);

  // 2. Changing clip frame length (with trim_out == null) changes videoKey and stops stale inline video
  cards = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
  findAll(cards[0], (n) => n.classList?.contains('h3csb-play-btn'))[0].click();
  assert.ok(sb._inlineVideoEl, 'Inline video starts playing before frame-length change');
  editor.state.boxes[0].frames = 49;
  sb.render();
  assert.equal(sb._inlineVideoEl, null, 'Changing clip frame length must stop stale inline video');
  assert.equal(sb._playingBoxId, null);

  // 3. Rebuilding the playing card itself (e.g. prompt edit) stops inline video cleanly instead of detaching/transplanting
  cards = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
  const card0Before = cards[0];
  findAll(card0Before, (n) => n.classList?.contains('h3csb-play-btn'))[0].click();
  assert.ok(sb._inlineVideoEl, 'Inline video starts playing before self-rebuild');
  editor.state.boxes[0].prompt = 'Rebuilt playing clip prompt';
  sb.render();
  cards = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
  assert.notEqual(cards[0], card0Before, 'Playing card rebuilds when its prompt changes');
  assert.equal(sb._inlineVideoEl, null, 'Rebuilding the playing card must stop inline video cleanly');
  assert.equal(cards[0].classList.contains('is-playing'), false, 'Rebuilt card must not stay stuck in .is-playing');
});

test('switching Studio host/editor invalidates _cardCache and binds card actions to the new editor', () => {
  setupStudioDom();
  const harnessA = makeStudioHarness(sampleState(), sampleStatus());
  const harnessB = makeStudioHarness(sampleState(), sampleStatus());
  const studio = harnessA.studio;
  const sb = studio.storyboardView;

  studio.setStoryboardActive(true);
  const cardsA = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
  assert.equal(cardsA.length, 3);
  const cardA0 = cardsA[0];

  // Switch singleton Studio to host B (which has matching clip IDs and identical initial fingerprint)
  studio.open(harnessB.host);
  studio.setStoryboardActive(true);
  const cardsB = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
  assert.equal(cardsB.length, 3);
  assert.notEqual(cardsB[0], cardA0, 'Editor swap must invalidate _cardCache and rebuild cards');

  // Mutating the rebuilt card's prompt must mutate editor B, never stale editor A
  const textareaB0 = findAll(cardsB[0], (n) => n.classList?.contains('h3csb-prompt-input'))[0];
  textareaB0.value = 'Edited on Node B only';
  textareaB0.dispatchEvent({ type: 'input' });
  assert.equal(harnessB.editor.state.boxes[0].prompt, 'Edited on Node B only', 'Card edits must target new editor');
  assert.notEqual(harnessA.editor.state.boxes[0].prompt, 'Edited on Node B only', 'Previous editor must not be mutated');
});

test('keyed reconciliation handles card reordering, cross-scene moves, selection-only reuse, and duplicate/missing box IDs', () => {
  setupStudioDom();
  const { studio, editor } = makeStudioHarness(sampleState(), sampleStatus());
  studio.setStoryboardActive(true);
  const sb = studio.storyboardView;

  // 1. Selection-only change reuses every card DOM node in place and preserves active inline playback
  const cardsInitial = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
  findAll(cardsInitial[0], (n) => n.classList?.contains('h3csb-play-btn'))[0].click();
  const playingVideo = sb._inlineVideoEl;
  assert.ok(playingVideo);

  editor.selected = 1;
  sb.render();
  const cardsAfterSel = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
  for (let i = 0; i < cardsInitial.length; i += 1) {
    assert.equal(cardsAfterSel[i], cardsInitial[i], `Selection-only render must reuse card ${i} DOM node`);
  }
  assert.equal(cardsAfterSel[0].classList.contains('is-selected'), false);
  assert.equal(cardsAfterSel[0].getAttribute('aria-current'), null);
  assert.equal(cardsAfterSel[1].classList.contains('is-selected'), true);
  assert.equal(cardsAfterSel[1].getAttribute('aria-current'), 'true');
  assert.equal(sb._inlineVideoEl, playingVideo, 'Selection-only render keeps inline video playing');
  sb.stopInlineVideo();

  // 2. Reordering cards and moving a clip across scenes reconciles sections and DOM order cleanly
  const [box0, box1, box2] = editor.state.boxes;
  editor.state.boxes = [box1, box0, box2];
  box0.new_scene = true; // moves box0 into Scene 2 while box2 becomes Scene 3
  sb.render();
  const sectionsAfterMove = findAll(sb.root, (n) => n.classList?.contains('h3csb-scene'));
  assert.equal(sectionsAfterMove.length, 3, 'Cross-scene move updates scene sections cleanly');
  const cardsAfterMove = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
  assert.deepEqual(cardsAfterMove.map((c) => c.dataset.boxId), ['b2', 'b1', 'b3']);
  assert.deepEqual(cardsAfterMove.map((c) => c.dataset.clipIndex), ['0', '1', '2']);

  // 3. Duplicate and missing box IDs fall back cleanly without thrashing _cardCache or stealing playback
  editor.state.boxes = [
    { id: 'dup', frames: 73, seed: 1, cut: true, new_scene: true, prompt: 'First dup' },
    { id: 'dup', frames: 73, seed: 2, cut: false, prompt: 'Second dup' },
    { frames: 73, seed: 3, cut: false, prompt: 'Missing id' },
  ];
  sb.render();
  const dupCards = findAll(sb.root, (n) => n.classList?.contains('h3csb-card'));
  assert.equal(dupCards.length, 3, 'Duplicate and missing box IDs still render all 3 cards');
  assert.equal(sb._cardCache.size, 3, 'Duplicate and missing box IDs get distinct _cardCache keys');
});


