import test from 'node:test';
import assert from 'node:assert/strict';
import { installDom, findAll } from './fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import {
  OPTIONAL_SOCKET_COPY,
  formatUnwiredSocketGuidance,
  missingSocketFromError,
  unwiredSocketError,
} from '../../web/h3c_copy.mjs';
import {
  REFERENCE_SOCKET_GROUPS,
  hasCollapsedOptionalSockets,
  isCanvasWiredRef,
  optionalSocketsExpanded,
  revealOptionalSocket,
  syncOptionalSockets,
  unwiredReferenceGroups,
} from '../../web/h3c_timeline_sockets.mjs';
import { fillReferenceSwitches } from '../../web/h3c_reference_switches.mjs';
import { TimelineEditor } from '../../web/h3c_timeline_editor.mjs';
import { ExpandedTimeline } from '../../web/h3c_expanded_timeline.mjs';
import { createEmptyPromptSpec } from '../../web/h3c_prompt_spec.mjs';

function setupDom() {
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
  proto.getBoundingClientRect ??= () => ({ left: 0, top: 0, right: 1200, bottom: 700, width: 1200, height: 700 });
  proto.getClientRects ??= () => [proto.getBoundingClientRect()];
  proto.setCustomValidity ??= () => {};
  proto.checkValidity ??= () => true;
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
  proto.focus ??= function focus() { document.activeElement = this; };
  proto.blur ??= function blur() { if (document.activeElement === this) document.activeElement = null; };
  proto.click = function click() {
    if (!this.disabled) {
      this.dispatchEvent({ type: 'click', target: this, bubbles: true, button: 0, preventDefault() {}, stopPropagation() {} });
    }
  };
  globalThis.getComputedStyle ??= () => ({ display: 'block', visibility: 'visible' });
}

setupDom();

function makeNode(inputs) {
  return {
    properties: {},
    inputs: inputs.map((slot) => ({ link: null, ...slot })),
    addInput(name, type, extra = {}) {
      this.inputs.push({ name, type, link: null, ...extra });
    },
    removeInput(index) {
      this.inputs.splice(index, 1);
    },
  };
}

function makeAllOptionalInputs() {
  return [
    { name: 'clip', type: 'CLIP', link: 1 },
    { name: 'vae', type: 'VAE', link: 2 },
    { name: 'images.image1', type: 'IMAGE', shape: 7 },
    { name: 'audios.audio1', type: 'AUDIO', shape: 7 },
    { name: 'videos.video1', type: 'VIDEO', shape: 7 },
    { name: 'video_audios.video_audio1', type: 'AUDIO', shape: 7 },
    { name: 'still_recipe', type: 'H3C_STILL_RECIPE', shape: 7 },
    { name: 'still_image', type: 'IMAGE', shape: 7 },
    { name: 'story', type: 'H3C_STORY', shape: 7 },
    { name: 'text_generator', type: 'STRING', shape: 7 },
    { name: 'trigger_words', type: 'STRING', shape: 7 },
  ];
}

function buttonBySocket(root, socket) {
  return findAll(root, (el) => el.tagName === 'BUTTON' && el.dataset?.revealSocket === socket)[0] ?? null;
}

function allRevealButtons(root) {
  return findAll(root, (el) => el.tagName === 'BUTTON' && Boolean(el.dataset?.revealSocket));
}

test('OPTIONAL_SOCKET_COPY defines socket, revealLabel, revealTooltip, and default copy for all optional socket groups', () => {
  const required = [
    'images',
    'audios',
    'videos',
    'video_audios',
    'trigger_words',
    'still_image',
    'text_generator',
    'still_recipe',
    'story',
  ];
  for (const key of required) {
    const entry = OPTIONAL_SOCKET_COPY[key];
    assert.ok(entry && typeof entry === 'object', `Expected OPTIONAL_SOCKET_COPY.${key}`);
    assert.equal(entry.socket, key);
    assert.ok(typeof entry.revealLabel === 'string' && entry.revealLabel.length > 0);
    assert.ok(typeof entry.revealTooltip === 'string' && entry.revealTooltip.includes(key));
    assert.ok(typeof entry.default === 'string' && entry.default.includes(key));
    assert.equal(missingSocketFromError(unwiredSocketError(key)), key);
    assert.equal(missingSocketFromError(formatUnwiredSocketGuidance(key)), key);
  }

  // Ordinary status/error strings mentioning common nouns or network sockets must not false-match socket names.
  assert.equal(missingSocketFromError('Generated 4 images.'), null);
  assert.equal(missingSocketFromError('Saved story draft.'), null);
  assert.equal(missingSocketFromError('Loaded 2 videos from disk.'), null);
  assert.equal(missingSocketFromError('Unrelated network timeout.'), null);
  assert.equal(missingSocketFromError('Failed to load images over WebSocket.'), null);
  assert.equal(missingSocketFromError('Story save failed: socket hang up'), null);
  assert.equal(missingSocketFromError('Failed to stream audios: WebSocket closed unexpectedly.'), null);
  assert.equal(missingSocketFromError('Videos upload aborted after socket reset by peer.'), null);
  // Explicit autogrow slot names and socket-guidance phrasing still match.
  assert.equal(missingSocketFromError('Missing input images.image1'), 'images');
  assert.equal(missingSocketFromError('Missing input audios.audio1'), 'audios');
  assert.equal(missingSocketFromError('Missing input videos.video1'), 'videos');
  assert.equal(missingSocketFromError('Missing input video_audios.video_audio1'), 'video_audios');
  assert.equal(missingSocketFromError('Reveal the hidden images socket on H3C_Timeline.'), 'images');
  assert.equal(missingSocketFromError('Missing audios socket on Timeline.'), 'audios');
  assert.equal(missingSocketFromError('Connect videos on the H3C_Timeline node.'), 'videos');
  assert.equal(missingSocketFromError('Socket story is not connected.'), 'story');
});

test('isCanvasWiredRef and unwiredReferenceGroups ignore Studio-owned, refmod, and problem entries', () => {
  assert.equal(isCanvasWiredRef(null), false);
  assert.equal(isCanvasWiredRef(undefined), false);
  assert.equal(isCanvasWiredRef({ name: 'image1', title: 'hero.png' }), true);
  assert.equal(isCanvasWiredRef({ name: 'image1', studio: true }), false);
  assert.equal(isCanvasWiredRef({ name: 'image2', refmod: true }), false);
  assert.equal(isCanvasWiredRef({ name: 'image3', problem: 'missing' }), false);
  assert.equal(isCanvasWiredRef({ name: 'audio1', audioClip: true }), false);
  assert.equal(isCanvasWiredRef({ name: 'audio2', voiceClip: true }), false);
  assert.equal(isCanvasWiredRef({ name: 'audio3', refmod: true }), false);

  const studioOnlyConnected = {
    images: [
      { name: 'image1', title: 'uploaded.png', studio: true },
      { name: 'image2', title: 'cached.refmod', refmod: true },
      { name: 'image3', title: 'broken.png', problem: 'missing' },
    ],
    audios: [
      { name: 'audio1', title: 'music.wav', audioClip: true },
      { name: 'audio2', title: 'voice.wav', voiceClip: true },
      { name: 'audio3', title: 'cached_audio.refmod', refmod: true },
    ],
    videos: [],
    video_audios: [],
  };
  assert.deepEqual(
    unwiredReferenceGroups(studioOnlyConnected),
    ['images', 'audios', 'videos', 'video_audios'],
  );

  // fillReferenceSwitches without explicit unwiredGroups (inferUnwiredReferenceGroups fallback)
  // keeps Reveal images and Reveal audio visible when only Studio-owned / refmod / problem entries exist.
  const revealed = [];
  const root = document.createElement('details');
  fillReferenceSwitches(
    root,
    [...studioOnlyConnected.images, ...studioOnlyConnected.audios],
    [],
    () => {},
    { revealSocket: (group) => revealed.push(group) },
  );
  assert.deepEqual(
    allRevealButtons(root).map((b) => b.dataset.revealSocket),
    ['images', 'audios', 'videos', 'video_audios'],
  );

  // Adding a real canvas-wired image hides Reveal images while keeping Reveal audio visible.
  const mixedConnected = {
    ...studioOnlyConnected,
    images: [...studioOnlyConnected.images, { name: 'image4', title: 'canvas.png' }],
  };
  assert.deepEqual(
    unwiredReferenceGroups(mixedConnected),
    ['audios', 'videos', 'video_audios'],
  );
  const mixedRoot = document.createElement('details');
  fillReferenceSwitches(
    mixedRoot,
    [...mixedConnected.images, ...mixedConnected.audios],
    [],
    () => {},
    { revealSocket: (group) => revealed.push(group) },
  );
  assert.deepEqual(
    allRevealButtons(mixedRoot).map((b) => b.dataset.revealSocket),
    ['audios', 'videos', 'video_audios'],
  );
});

test('revealOptionalSocket targets images, audios, videos, video_audios, and trigger_words individually without expanding unrelated sockets', () => {
  const expectedSlot = {
    images: 'images.image1',
    audios: 'audios.audio1',
    videos: 'videos.video1',
    video_audios: 'video_audios.video_audio1',
    trigger_words: 'trigger_words',
  };

  for (const [group, slotName] of Object.entries(expectedSlot)) {
    const node = makeNode(makeAllOptionalInputs());
    syncOptionalSockets(node);
    assert.deepEqual(node.inputs.map((i) => i.name), ['clip', 'vae']);

    const res = revealOptionalSocket(node, group);
    assert.equal(res.group, group);
    assert.equal(res.revealed, 1);
    assert.equal(res.alreadyVisible, true);
    assert.deepEqual(node.inputs.map((i) => i.name), ['clip', 'vae', slotName]);
    assert.equal(optionalSocketsExpanded(node), false);
    assert.equal(hasCollapsedOptionalSockets(node), true);
  }
});

test('fillReferenceSwitches renders targeted reveal buttons in empty and partially wired states and hides them when revealSocket is unavailable', () => {
  const revealed = [];
  const revealSocket = (group) => revealed.push(group);

  // Empty state: all 4 reference groups
  const emptyRoot = document.createElement('details');
  fillReferenceSwitches(emptyRoot, [], [], () => {}, {
    revealSocket,
    unwiredGroups: unwiredReferenceGroups({ images: [], audios: [], videos: [], video_audios: [] }),
  });
  assert.deepEqual(
    allRevealButtons(emptyRoot).map((b) => b.dataset.revealSocket),
    ['images', 'audios', 'videos', 'video_audios'],
  );
  for (const group of REFERENCE_SOCKET_GROUPS) {
    const btn = buttonBySocket(emptyRoot, group);
    assert.equal(btn.textContent, OPTIONAL_SOCKET_COPY[group].revealLabel);
    btn.click();
  }
  assert.deepEqual(revealed, ['images', 'audios', 'videos', 'video_audios']);

  // Partially wired state: one image connected -> audios, videos, video_audios still have reveal buttons
  revealed.length = 0;
  const partialRoot = document.createElement('details');
  const oneImage = [{ name: 'image1', title: 'hero.png' }];
  fillReferenceSwitches(partialRoot, oneImage, [], () => {}, {
    revealSocket,
    unwiredGroups: unwiredReferenceGroups({ images: oneImage, audios: [], videos: [], video_audios: [] }),
  });
  assert.equal(buttonBySocket(partialRoot, 'images'), null);
  assert.deepEqual(
    allRevealButtons(partialRoot).map((b) => b.dataset.revealSocket),
    ['audios', 'videos', 'video_audios'],
  );
  buttonBySocket(partialRoot, 'audios').click();
  buttonBySocket(partialRoot, 'videos').click();
  buttonBySocket(partialRoot, 'video_audios').click();
  assert.deepEqual(revealed, ['audios', 'videos', 'video_audios']);

  // Fully wired state: zero reveal buttons
  const fullRoot = document.createElement('details');
  fillReferenceSwitches(
    fullRoot,
    [
      { name: 'image1', title: 'hero.png' },
      { name: 'audio1', title: 'score.wav' },
      { name: 'video1', title: 'motion.mp4' },
      { name: 'video_audio1', title: 'motion.wav' },
    ],
    [],
    () => {},
    { revealSocket, unwiredGroups: [] },
  );
  assert.equal(allRevealButtons(fullRoot).length, 0);

  // Without revealSocket callback: zero reveal buttons in both empty and partial states
  const noRevealEmpty = document.createElement('details');
  fillReferenceSwitches(noRevealEmpty, [], [], () => {});
  assert.equal(allRevealButtons(noRevealEmpty).length, 0);

  const noRevealPartial = document.createElement('details');
  fillReferenceSwitches(noRevealPartial, oneImage, [], () => {});
  assert.equal(allRevealButtons(noRevealPartial).length, 0);
});

test('TimelineEditor renderChips exposes inline reveal actions when empty and hides them without revealOptionalSocket', () => {
  const revealed = [];
  const editor = Object.assign(Object.create(TimelineEditor.prototype), {
    host: {
      revealOptionalSocket: (group) => { revealed.push(group); return true; },
    },
    chipsEl: document.createElement('div'),
    _chipsSig: '',
  });

  editor.renderChips({ images: [], audios: [], videos: [], video_audios: [] });
  assert.deepEqual(
    allRevealButtons(editor.chipsEl).map((b) => b.dataset.revealSocket),
    ['images', 'videos', 'video_audios', 'audios'],
  );
  for (const group of ['images', 'videos', 'video_audios', 'audios']) {
    buttonBySocket(editor.chipsEl, group).click();
  }
  assert.deepEqual(revealed, ['images', 'videos', 'video_audios', 'audios']);

  // Without revealOptionalSocket, no reveal buttons render
  editor.host = {};
  editor.renderChips({ images: [], audios: [], videos: [], video_audios: [] });
  assert.equal(allRevealButtons(editor.chipsEl).length, 0);
});

test('Raw and structured prompt surfaces show compact Reveal trigger_words row when unwired and switch back to wired banner once connected', () => {
  const revealed = [];
  let currentTriggerWords = { wired: false, sourceTitle: '', tokens: '', tokensSource: null };
  const spec = createEmptyPromptSpec();
  spec.style = 'Clean anime cel shading.';
  spec.shots[0].action_chain.primary_action = 'A courier glances up at the rain.';

  const state = model.parseState(JSON.stringify({
    prompt: '',
    requires: ['prompt-spec-1'],
    boxes: [{ id: 'a', frames: 124, exact: true, seed: 1, cut: true, prompt: '', prompt_spec: spec }],
  }));

  const host = {
    context: () => 39,
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    hasTextAi: () => false,
    aiSettingsChecked: () => true,
    refreshTextAiStatus: () => Promise.resolve(false),
    triggerWordsInfo: () => currentTriggerWords,
    revealOptionalSocket: (group) => { revealed.push(group); return true; },
  };

  const editor = Object.assign(Object.create(TimelineEditor.prototype), {
    state,
    selected: 0,
    picked: null,
    rawPrompt: true,
    host,
    sectionMarks: [],
    frameImages: { root: document.createElement('div'), target: { kind: 'shot', shot: 1 }, open() {}, destroy() {} },
    replacements: { close() {}, destroy() {} },
    cast: { changed() {}, destroy() {} },
    card: { hide() {} },
    selectedShot: 1,
    activeTab: 'prompt',
    previewsEl: document.createElement('div'),
    structureEl: document.createElement('div'),
    sectionsButton: document.createElement('button'),
    rawButton: document.createElement('button'),
    promptEl: document.createElement('textarea'),
    promptMarks: { root: document.createElement('div'), render() {}, destroy() {} },
    rawPromptEl: document.createElement('div'),
    video() { return this.state.boxes[this.selected]; },
    box() { return this.video(); },
    pickedLayer: () => null,
    pickedInfo: () => ({ tags: [] }),
    referenceOptions: () => [],
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    connectedSets: () => ({ images: new Set(), audios: new Set(), videos: new Set(), video_audios: new Set() }),
    runsFlf: () => false,
    fillStill() {},
    shotSplit: () => document.createElement('div'),
    savedStills: () => document.createElement('div'),
    flushTyping() {},
  });
  Object.defineProperty(editor, 'readOnly', { value: [], configurable: true });
  editor.promptMarks.root.append(editor.promptEl);
  editor.rawPromptEl.append(editor.promptMarks.root);

  // Raw prompt unwired state: visible compact row with Reveal trigger_words button
  editor.renderPrompt();
  const rawNotice = findAll(editor.rawPromptEl, (el) => el.className === 'h3ct-trigger-notice')[0];
  assert.ok(rawNotice);
  assert.equal(rawNotice.hidden, false);
  assert.equal(rawNotice.dataset.state, 'unwired');
  const rawRevealBtn = buttonBySocket(rawNotice, 'trigger_words');
  assert.ok(rawRevealBtn && !rawRevealBtn.hidden);
  assert.equal(rawRevealBtn.textContent, OPTIONAL_SOCKET_COPY.trigger_words.revealLabel);
  rawRevealBtn.click();
  assert.deepEqual(revealed, ['trigger_words']);

  // Structured prompt unwired state: rawNotice hides, structuredNotice shows Reveal trigger_words button
  editor.rawPrompt = false;
  editor.renderPrompt();
  assert.equal(rawNotice.hidden, true);
  const structuredNotice = findAll(editor.structureEl, (el) => el.className === 'h3pf-trigger-notice')[0];
  assert.ok(structuredNotice);
  assert.equal(structuredNotice.hidden, false);
  assert.equal(structuredNotice.dataset.state, 'unwired');
  const structuredRevealBtn = buttonBySocket(structuredNotice, 'trigger_words');
  assert.ok(structuredRevealBtn && !structuredRevealBtn.hidden);
  structuredRevealBtn.click();
  assert.deepEqual(revealed, ['trigger_words', 'trigger_words']);

  // Wiring trigger_words switches both surfaces back to the wired banner and hides the reveal button
  currentTriggerWords = {
    wired: true,
    sourceTitle: 'Lora Loader',
    tokens: 'cel_lineart',
    tokensSource: 'static',
  };
  editor._syncTriggerWordsNotice();
  assert.equal(structuredNotice.hidden, false);
  assert.equal(structuredNotice.dataset.state, 'wired');
  assert.equal(structuredRevealBtn.hidden, true);
  assert.match(structuredNotice.textContent, /Lora Loader/);
  assert.match(structuredNotice.textContent, /cel_lineart/);

  editor.rawPrompt = true;
  editor.renderPrompt();
  assert.equal(rawNotice.hidden, false);
  assert.equal(rawNotice.dataset.state, 'wired');
  assert.equal(rawRevealBtn.hidden, true);
  assert.match(rawNotice.textContent, /cel_lineart/);
});

test('ExpandedTimeline composer and plug popover expose contextual reveal actions for unwired reference groups', () => {
  const revealed = [];
  let connected = { images: [], audios: [], videos: [], video_audios: [] };
  let stored = JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [{ id: 'a1', frames: 48, exact: true, seed: 1, cut: true, prompt: 'Rain on cobblestones.' }],
  });
  const host = {
    read: () => stored,
    write: (text) => { stored = text; },
    context: () => 39,
    settings: () => ({ width: 512, height: 512, context_frames: 39 }),
    connected: () => connected,
    viewUrl: (file) => `/view?filename=${file.filename}`,
    watch: () => ({ running: false }),
    runningBox: () => null,
    title: () => 'Reveal test',
    titleOf: (id) => id,
    changed() {},
    story: () => null,
    hasVideo: () => false,
    revealOptionalSocket: (group) => { revealed.push(group); return true; },
  };

  const editor = new TimelineEditor(host);
  host.editor = editor;
  document.body.append(editor.root);
  const expanded = new ExpandedTimeline(editor);
  editor.expandedTimeline = expanded;
  document.body.append(expanded.root);
  expanded.setActive(true);
  expanded.openClipComposer(0, null, expanded.root);

  // Composer shows all 4 unwired reveal buttons
  assert.deepEqual(
    allRevealButtons(expanded._composerEl).map((b) => b.dataset.revealSocket),
    ['images', 'audios', 'videos', 'video_audios'],
  );
  buttonBySocket(expanded._composerEl, 'audios').click();
  assert.deepEqual(revealed, ['audios']);

  // Plug popover also shows unwired reveal buttons
  const plugBtn = findAll(expanded._composerEl, (el) => el.dataset?.plugClip === 'a1')[0];
  assert.ok(plugBtn);
  plugBtn.click();
  const popReveal = findAll(document.body, (el) => el.className === 'h3cet-pop-reveal')[0];
  assert.ok(popReveal, 'Expected .h3cet-pop-reveal inside plug popover');
  assert.deepEqual(
    allRevealButtons(popReveal).map((b) => b.dataset.revealSocket),
    ['images', 'audios', 'videos', 'video_audios'],
  );
  buttonBySocket(popReveal, 'video_audios').click();
  assert.deepEqual(revealed, ['audios', 'video_audios']);

  // Partially wired (one image connected): composer shows remaining 3 groups
  connected = { images: [{ name: 'image1', title: 'hero.png' }], audios: [], videos: [], video_audios: [] };
  expanded.render();
  assert.deepEqual(
    allRevealButtons(expanded._composerEl).map((b) => b.dataset.revealSocket),
    ['audios', 'videos', 'video_audios'],
  );

  // Without revealOptionalSocket: zero reveal buttons in composer
  delete host.revealOptionalSocket;
  expanded.render();
  assert.equal(allRevealButtons(expanded._composerEl).length, 0);
  expanded.destroy();
});
