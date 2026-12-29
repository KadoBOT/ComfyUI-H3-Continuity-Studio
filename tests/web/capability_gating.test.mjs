import test from 'node:test';
import assert from 'node:assert/strict';
import { buttonNamed, findAll, installDom } from './fake_dom.mjs';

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
  proto.getBoundingClientRect ??= () => ({ left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100 });
  proto.getClientRects ??= () => [proto.getBoundingClientRect()];
  proto.setCustomValidity ??= () => {};
  proto.checkValidity ??= () => true;
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
  proto.focus = function focus() { document.activeElement = this; };
  proto.blur = function blur() { if (document.activeElement === this) document.activeElement = null; };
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

setupDom();
const { computeStudioCapabilities } = await import('../../web/h3c_timeline_sockets.mjs');
const { fillReferenceSwitches } = await import('../../web/h3c_reference_switches.mjs');
const { StillPromptPreparation } = await import('../../web/h3c_still_prompt_preparation.mjs');
const { StillBatchControl } = await import('../../web/h3c_still_batch.mjs');
const { TimelineEditor } = await import('../../web/h3c_timeline_editor.mjs');
const { Studio } = await import('../../web/h3c_studio.mjs');

function makeStarterHost({
  state = { version: 1, prompt: '', boxes: [{ id: 'b1', frames: 56, seed: 1, cut: true, prompt: 'A quiet road.' }] },
  connected = { images: [], audios: [], videos: [], video_audios: [] },
  textGenerator = false,
  stillImage = false,
  storyNode = null,
  stillBatchState = null,
  stillPromptJob = null,
} = {}) {
  let stored = JSON.stringify(state);
  let conn = connected;
  let hasTextGen = textGenerator;
  let hasStill = stillImage;
  let story = storyNode;
  let batch = stillBatchState;
  let promptJob = stillPromptJob;
  const revealed = [];

  const host = {
    read: () => stored,
    write: (text) => { stored = text; },
    context: () => 39,
    connected: () => conn,
    viewUrl: (file) => `/view?filename=${file?.filename ?? ''}`,
    watch: () => ({ running: false }),
    runningBox: () => null,
    title: () => 'Starter sequence',
    changed() {},
    story: () => story,
    hasTextGenerator: () => hasTextGen,
    hasStillImageInput: () => hasStill,
    prepareStillPrompts: async () => null,
    stillPromptInstructions: async () => '',
    stillPromptJob: () => promptJob,
    startStillBatch: async () => null,
    stillBatch: () => batch,
    stillBatchOutcome: () => null,
    stillBatchBusy: () => false,
    revealOptionalSocket: (socketName, opts) => {
      revealed.push({ socketName, opts: opts ?? null });
      return { revealed: 1, group: socketName };
    },
    hasVideo: () => true,
    queue: async () => {},
    savedBar: document.createElement('span'),
    // Mutators for live refresh tests
    setConnected(next) { conn = next; },
    setTextGenerator(next) { hasTextGen = Boolean(next); },
    setStillImage(next) { hasStill = Boolean(next); },
    setStory(next) { story = next; },
    setStillBatch(next) { batch = next; },
    setStillPromptJob(next) { promptJob = next; },
    revealed,
  };
  const editor = new TimelineEditor(host);
  host.editor = editor;
  return { host, editor, revealed };
}

test('computeStudioCapabilities reports clean starter state and promotes on live sockets or saved data', () => {
  const emptyState = { version: 1, prompt: '', boxes: [{ id: 'b1', frames: 56, cut: true, prompt: 'Opening.' }] };
  const starterHost = {
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    story: () => null,
    hasTextGenerator: () => false,
    hasStillImageInput: () => false,
    stillBatch: () => null,
    stillPromptJob: () => null,
  };

  const starter = computeStudioCapabilities(starterHost, emptyState);
  assert.equal(starter.showReferencesSidebarDefault, false);
  assert.equal(starter.showStoryTab, false);
  assert.equal(starter.showCastTab, false);
  assert.equal(starter.showReferencesTab, false);
  assert.equal(starter.showStoryQuickButton, false);
  assert.equal(starter.showStillsControls, false);
  assert.equal(starter.showStillShotsTab, false);

  const withStoryData = computeStudioCapabilities(starterHost, {
    ...emptyState,
    story: { title: 'The overpass', premise: '' },
  });
  assert.equal(withStoryData.showStoryTab, true);
  assert.equal(withStoryData.showStoryQuickButton, true);
  assert.equal(withStoryData.showCastTab, false);

  const withCastData = computeStudioCapabilities(starterHost, {
    ...emptyState,
    bible: { entities: [{ name: 'Mara' }] },
  });
  assert.equal(withCastData.showCastTab, true);
  assert.equal(withCastData.showStoryTab, false);

  const withStillData = computeStudioCapabilities(starterHost, {
    version: 1,
    boxes: [{ id: 'b1', frames: 56, cut: true, prompt: 'Opening.', first: 'image1' }],
  });
  assert.equal(withStillData.showStillsControls, true);
  assert.equal(withStillData.showStillShotsTab, true);
});

test('empty References sidebar renders inline Reveal references socket button when host supports socket reveal', () => {
  const root = document.createElement('details');
  let revealed = 0;
  fillReferenceSwitches(root, [], [], () => {}, {
    revealReferences: () => { revealed += 1; },
  });
  const revealBtn = buttonNamed(root, 'Reveal references socket');
  assert.ok(revealBtn, 'Expected inline Reveal references socket button');
  revealBtn.click();
  assert.equal(revealed, 1);

  // Without revealReferences callback, no reveal button is rendered
  const rootNoReveal = document.createElement('details');
  fillReferenceSwitches(rootNoReveal, [], [], () => {});
  assert.equal(
    findAll(rootNoReveal, (n) => n.tagName === 'BUTTON' && n.textContent === 'Reveal references socket').length,
    0,
  );
});

test('minimal starter Studio collapses References, hides unwired toolbar controls and Still shots, and moves optional tabs into + Tools', () => {
  setupDom();
  const { host, editor, revealed } = makeStarterHost();
  const studio = new Studio();
  studio.open(host);

  // References sidebar collapsed on desktop when zero references connected
  assert.equal(studio.referencesVisible, false);
  assert.equal(studio.library.hidden, true);
  assert.equal(studio.libraryToggle.hidden, false);

  // Primary tab strip shows only Viewer; Story, Cast, References live in + Tools
  assert.equal(studio.pageButtons.viewer.hidden, false);
  assert.equal(studio.pageButtons.story.hidden, true);
  assert.equal(studio.pageButtons.cast.hidden, true);
  assert.equal(studio.pageButtons.assets.hidden, true);
  assert.equal(studio.toolsMenuWrap.hidden, false);
  assert.equal(studio.toolsMenuItems.story.hidden, false);
  assert.equal(studio.toolsMenuItems.cast.hidden, false);
  assert.equal(studio.toolsMenuItems.assets.hidden, false);

  // All 4 unwired AI / stills toolbar controls hidden
  assert.equal(studio.storyQuickButton.hidden, true);
  assert.equal(editor.stillsToggleButton.hidden, true);
  assert.equal(editor.frameImages.preparation.root.hidden, true);
  assert.equal(editor.stillBatch.root.hidden, true);

  // Clip Inspector hides Still shots tab
  assert.equal(editor.tabButtons.still.hidden, true);

  // Opening Story from + Tools opens its setup banner with working Reveal socket action
  studio.toolsMenuButton.click();
  assert.equal(studio.toolsMenu.hidden, false);
  assert.equal(studio.toolsMenuButton.getAttribute('aria-expanded'), 'true');
  studio.toolsMenuItems.story.click();
  assert.equal(studio.toolsMenu.hidden, true);
  assert.equal(studio.focusPage, 'story');
  assert.equal(studio.storySocketBanner.hidden, false);
  const revealStoryBtn = findAll(studio.storySocketBanner, (n) => n.classList?.contains('h3c-socket-reveal-btn'))[0];
  assert.ok(revealStoryBtn);
  revealStoryBtn.click();
  assert.equal(revealed.at(-1)?.socketName, 'text_generator');

  // Keyboard navigation across workspace header only touches visible tabs (Viewer only on starter)
  studio.backToViewer();
  studio.pageButtons.viewer.focus();
  studio.pageButtons.viewer.dispatchEvent({ type: 'keydown', key: 'ArrowRight', preventDefault() {}, stopPropagation() {} });
  assert.equal(studio.focusPage, null, 'ArrowRight must not jump to hidden optional tabs');
});

test('wiring images, text_generator, and still_image promotes matching tabs, sidebar, and toolbar controls immediately on refresh', () => {
  setupDom();
  const { host, editor } = makeStarterHost();
  const studio = new Studio();
  studio.open(host);

  // 1. Connect images -> promotes References tab and opens References sidebar
  host.setConnected({ images: [{ name: 'image1', title: 'hero.png' }], audios: [], videos: [], video_audios: [] });
  studio.refresh();
  assert.equal(studio.pageButtons.assets.hidden, false);
  assert.equal(studio.toolsMenuItems.assets.hidden, true);
  assert.equal(studio.referencesVisible, true);
  assert.equal(studio.toolsMenuWrap.hidden, false, '+ Tools stays visible while Story and Cast are still unwired');

  // 2. Connect text_generator -> promotes Story tab and storyQuickButton
  host.setTextGenerator(true);
  studio.refresh();
  assert.equal(studio.pageButtons.story.hidden, false);
  assert.equal(studio.toolsMenuItems.story.hidden, true);
  assert.equal(studio.storyQuickButton.hidden, false);

  // 3. Connect still_image -> promotes Cast tab, Still shots tab, and all 3 stills toolbar controls; hides + Tools
  host.setStillImage(true);
  studio.refresh();
  assert.equal(studio.pageButtons.cast.hidden, false);
  assert.equal(studio.toolsMenuItems.cast.hidden, true);
  assert.equal(studio.toolsMenuWrap.hidden, true, '+ Tools hides once all optional tabs are promoted');
  assert.equal(editor.frameImages.preparation.root.hidden, false);
  assert.equal(editor.stillBatch.root.hidden, false);
  assert.equal(editor.stillsToggleButton.hidden, false);
  assert.equal(editor.tabButtons.still.hidden, false);
});

test('explicit user toggle of References sidebar is respected across refresh and snapshot restore', () => {
  setupDom();
  const { host } = makeStarterHost({
    connected: { images: [{ name: 'image1', title: 'hero.png' }], audios: [], videos: [], video_audios: [] },
  });
  const studio = new Studio();
  studio.open(host);
  assert.equal(studio.referencesVisible, true, 'Starts open on desktop when references are connected');

  // User explicitly closes References sidebar
  studio.libraryToggle.click();
  assert.equal(studio.referencesVisible, false);

  // Refresh must NOT force it back open
  studio.refresh();
  assert.equal(studio.referencesVisible, false);

  // Snapshot / restore preserves explicit user preference
  const snap = studio.snapshot();
  assert.equal(snap.referencesVisible, false);
  studio.setReferencesVisible(true, { user: false });
  studio.restoreSnapshot(snap);
  assert.equal(studio.referencesVisible, false);
});

test('StillPromptPreparation and StillBatchControl stay visible during active jobs even when still_image is unwired', () => {
  setupDom();
  const { host, editor } = makeStarterHost({ stillImage: false });
  const prep = new StillPromptPreparation(editor);
  const batchCtrl = new StillBatchControl(editor);
  prep.render();
  batchCtrl.render();
  assert.equal(prep.root.hidden, true);
  assert.equal(batchCtrl.root.hidden, true);

  host.setStillPromptJob({ id: 'job1' });
  host.setStillBatch({ state: 'running', completed: 0, total: 2 });
  prep.render();
  batchCtrl.render();
  assert.equal(prep.root.hidden, false);
  assert.equal(batchCtrl.root.hidden, false);
});
