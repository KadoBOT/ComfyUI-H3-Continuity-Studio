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
  proto.close ??= function close() { this.open = false; };
  proto.showModal ??= function showModal() { this.open = true; };
  proto.insertBefore ??= function insertBefore(node, ref) {
    if (!node) return node;
    if (node.parentNode) node.remove();
    const idx = ref ? this.children.indexOf(ref) : -1;
    if (idx < 0) {
      this.append(node);
    } else {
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
    history: { endGroup() {}, flush() {}, capture() {}, undo() {}, redo() {}, list: () => [], index: -1 },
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

  const withEmptyPictures = computeStudioCapabilities(starterHost, {
    ...emptyState,
    pictures: [],
  });
  assert.equal(withEmptyPictures.showReferencesSidebarDefault, false);
  assert.equal(withEmptyPictures.showStillShotsTab, false);

  const withPicturesData = computeStudioCapabilities(starterHost, {
    ...emptyState,
    pictures: [{ slot: 'image17', file: { filename: 'grab_b1_f24.png', type: 'output' }, title: 'Clip 1 · f24' }],
  });
  assert.equal(withPicturesData.showReferencesSidebarDefault, true);
  assert.equal(withPicturesData.showReferencesTab, true);
  assert.equal(withPicturesData.showStillsControls, false);
  assert.equal(withPicturesData.showStillShotsTab, false);
});

test('reopening a saved timeline with state.pictures opens the Slots sidebar by default on desktop', () => {
  setupDom();
  const { host, editor } = makeStarterHost();
  editor.state.pictures = [{ slot: 'image17', file: { filename: 'grab_b1_f24.png', type: 'output' }, title: 'Clip 1 · f24' }];
  editor.commit();
  const studio = new Studio();
  studio.open(host);

  assert.equal(studio.referencesVisible, true, 'Slots sidebar opens by default on desktop when state.pictures is non-empty');
  assert.equal(studio.library.hidden, false);
  assert.equal(studio.pageButtons.assets.hidden, false);
  assert.equal(editor.tabButtons.still.hidden, true, 'Still shots tab stays hidden when only state.pictures is present');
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

test('Item 1: External HTTP AI is probed on Studio.open() and promotes Story tab and storyQuickButton', async () => {
  setupDom();
  const { host } = makeStarterHost();
  let aiHttpReady = false;
  let checked = false;
  let refreshCalls = 0;
  host.aiSettingsChecked = () => checked;
  host.hasTextAi = () => Boolean(host.hasTextGenerator() || aiHttpReady);
  host.setAiHttpReady = (ready) => {
    checked = true;
    aiHttpReady = Boolean(ready);
    studio.renderNavigation();
  };
  host.refreshTextAiStatus = async () => {
    refreshCalls += 1;
    host.setAiHttpReady(true);
    return true;
  };

  const studio = new Studio();
  studio.open(host);
  assert.equal(refreshCalls, 1, 'Studio.open() must probe refreshTextAiStatus when not yet checked');
  await Promise.resolve();
  assert.equal(studio.pageButtons.story.hidden, false, 'Story tab promotes when External HTTP AI is ready');
  assert.equal(studio.storyQuickButton.hidden, false, 'storyQuickButton promotes when External HTTP AI is ready');
  assert.equal(studio.toolsMenuItems.story.hidden, true);
  assert.match(studio.toolsMenuItems.story.textContent, /Connect socket or AI API/);
});

test('Item 3: openStillTarget and explicit setTab(still) keep Still shots open on unwired host until leaving tab or switching host', () => {
  setupDom();
  const { host, editor } = makeStarterHost({ stillImage: false });
  const studio = new Studio();
  studio.open(host);

  assert.equal(editor.tabButtons.still.hidden, true);
  assert.equal(editor.activeTab, 'prompt');

  // Explicit openStillTarget keeps Still shots tab visible and active across renderPanel/refresh
  editor.openStillTarget('b1', { kind: 'first' });
  assert.equal(editor.activeTab, 'still');
  assert.equal(editor.tabButtons.still.hidden, false);
  studio.refresh();
  assert.equal(editor.activeTab, 'still', 'Studio.refresh() must not bounce back to Clip');
  assert.equal(editor.tabButtons.still.hidden, false);

  // Switching back to Clip clears opt-in and re-hides unwired Still shots
  editor.setTab('prompt');
  assert.equal(editor.activeTab, 'prompt');
  assert.equal(editor.tabButtons.still.hidden, true);

  // Explicit setTab('still') also opts in, and switching host resets opt-in
  editor.setTab('still');
  assert.equal(editor.activeTab, 'still');
  assert.equal(editor.tabButtons.still.hidden, false);
  const { host: host2, editor: editor2 } = makeStarterHost({ stillImage: false });
  studio.open(host2);
  assert.equal(editor2.tabButtons.still.hidden, true);
});

test('Item 4: saved-data detectors match real Studio schema shapes and multi-shot stills toggle stays in sync', () => {
  const emptyBoxes = [{ id: 'b1', frames: 56, cut: true, prompt: 'Opening.' }];
  const unwiredHost = {
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    story: () => null,
    hasTextGenerator: () => false,
    hasStillImageInput: () => false,
    stillBatch: () => null,
    stillPromptJob: () => null,
  };

  // bible.style as { look } object promotes Cast
  const withStyleObj = computeStudioCapabilities(unwiredHost, {
    version: 1,
    boxes: emptyBoxes,
    bible: { style: { look: '35mm Kodak Portra grain' } },
  });
  assert.equal(withStyleObj.showCastTab, true);

  // still_prompt_preparation.instructions promotes Stills
  const withInstructions = computeStudioCapabilities(unwiredHost, {
    version: 1,
    boxes: emptyBoxes,
    still_prompt_preparation: { version: 1, instructions: 'Keep framing tight.', prompts: [] },
  });
  assert.equal(withInstructions.showStillsControls, true);
  assert.equal(withInstructions.showStillShotsTab, true);

  // Non-default parseStoryMeta fields promote Story, while defaults do not
  const withDefaultMeta = computeStudioCapabilities(unwiredHost, {
    version: 1,
    boxes: emptyBoxes,
    story: {
      title: '', premise: '', rules: '', format: '', template: '',
      continuity_notes: '', total_seconds: 0, pacing: 'auto',
      clip_count: 0, dialogue_mode: 'auto', dialogue_language: '',
      audio_mood: '', prompt_detail: 'standard',
    },
  });
  assert.equal(withDefaultMeta.showStoryTab, false);

  for (const patch of [
    { format: 'short film' },
    { dialogue_language: 'Japanese' },
    { audio_mood: 'tense' },
    { total_seconds: 24 },
    { clip_count: 4 },
    { pacing: 'fast' },
    { dialogue_mode: 'spoken' },
    { prompt_detail: 'rich' },
  ]) {
    const caps = computeStudioCapabilities(unwiredHost, { version: 1, boxes: emptyBoxes, story: patch });
    assert.equal(caps.showStoryTab, true, `Expected story field ${JSON.stringify(patch)} to promote Story`);
  }

  // Multi-shot clip keeps stillsToggleButton visible across Studio.refresh()
  setupDom();
  const multiShotState = {
    version: 1,
    prompt: '',
    boxes: [{
      id: 'b1',
      frames: 72,
      cut: true,
      prompt: 'detailed_description:\n[Shot 1] Wide shot.\n[Shot 2] At 00:01.500, Close-up on hands.',
    }],
  };
  const { host, editor } = makeStarterHost({ state: multiShotState, stillImage: false });
  const studio = new Studio();
  studio.open(host);
  editor.renderStills();
  assert.equal(editor.stillsEl.hidden, false, 'Multi-shot clip opens stills strip');
  assert.equal(editor.stillsToggleButton.hidden, false, 'Multi-shot clip shows stills toggle');
  studio.refresh();
  assert.equal(editor.stillsToggleButton.hidden, false, 'Studio.refresh() keeps stills toggle visible when stills strip is shown');
});

test('Item 5: + Tools popover supports ArrowDown/ArrowUp, active cue, focus restoration, and focus transfer when hiding', () => {
  setupDom();
  const { host } = makeStarterHost();
  const studio = new Studio();
  studio.open(host);

  // ArrowDown on + Tools button opens menu and focuses first item; ArrowUp focuses last item
  studio.toolsMenuButton.focus();
  studio.toolsMenuButton.dispatchEvent({ type: 'keydown', key: 'ArrowDown', preventDefault() {}, stopPropagation() {} });
  assert.equal(studio.toolsMenu.hidden, false);
  assert.equal(document.activeElement, studio.toolsMenuItems.story);

  studio.closeToolsMenu({ restoreFocus: true });
  assert.equal(document.activeElement, studio.toolsMenuButton);

  studio.toolsMenuButton.dispatchEvent({ type: 'keydown', key: 'ArrowUp', preventDefault() {}, stopPropagation() {} });
  assert.equal(studio.toolsMenu.hidden, false);
  assert.equal(document.activeElement, studio.toolsMenuItems.assets);

  // Clicking unpromoted Story shows active cue on + Tools button and restores focus to + Tools on backToViewer()
  studio.toolsMenuItems.story.click();
  assert.equal(studio.focusPage, 'story');
  assert.equal(studio.toolsMenuButton.classList.contains('is-active'), true);
  assert.equal(studio.toolsMenuButton.getAttribute('aria-current'), 'page');
  assert.equal(studio.toolsMenuButton.textContent, '+ Tools · Story');

  studio.backToViewer();
  assert.equal(document.activeElement, studio.toolsMenuButton, 'backToViewer() restores focus to + Tools trigger');
  assert.equal(studio.toolsMenuButton.classList.contains('is-active'), false);
  assert.equal(studio.toolsMenuButton.textContent, '+ Tools');

  // If all optional tools promote while + Tools button has focus, focus transfers to a visible tab
  studio.toolsMenuButton.focus();
  host.setTextGenerator(true);
  host.setStillImage(true);
  studio.refresh();
  assert.equal(studio.toolsMenuWrap.hidden, true);
  assert.equal(document.activeElement, studio.pageButtons.viewer, 'Focus transfers to visible Viewer tab when + Tools hides');
});

test('Round-2 Item 1: restoreSnapshot() preserves _referencesUserToggled so Slots auto-opens after connecting sockets', () => {
  setupDom();
  const { host } = makeStarterHost();
  const studio = new Studio();
  studio.open(host);
  assert.equal(studio.referencesVisible, false);
  assert.equal(studio._referencesUserToggled, false);

  // Close Studio (e.g. after Reveal references socket), connect a reference, and reopen Studio
  studio.close();
  host.setConnected({ images: [{ name: 'image1', title: 'Hero', file: 'hero.png' }], audios: [], videos: [], video_audios: [] });
  studio.open(host);
  assert.equal(studio._referencesUserToggled, false, 'Untoggled starter snapshot preserves _referencesUserToggled = false');
  assert.equal(studio.referencesVisible, true, 'Slots sidebar auto-opens on reopen after connecting references');

  // If the user explicitly toggles Slots closed, that preference persists across close/reopen
  studio.setReferencesVisible(false, { user: true });
  assert.equal(studio._referencesUserToggled, true);
  studio.close();
  studio.open(host);
  assert.equal(studio._referencesUserToggled, true, 'Explicit user toggle persists across snapshot restore');
  assert.equal(studio.referencesVisible, false, 'Explicitly collapsed Slots sidebar stays closed on reopen');
});

test('Round-2 Item 2: renderPanel() and restoreSnapshot() do not re-latch _stillTabOptIn on context switch or socket disconnect', () => {
  setupDom();
  let ctx = 'project-a';
  let serialized = JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [{ id: 'b1', frames: 72, cut: true, prompt: 'Project A prompt' }],
  });
  const { host, editor } = makeStarterHost({ stillImage: false });
  editor.host.referenceContext = () => ctx;
  editor.host.read = () => serialized;
  editor.load();

  // Explicit openStillTarget opts in, then project switch clears _stillTabOptIn and renders fallback Clip tab on that tick
  editor.openStillTarget('b1', { kind: 'first' });
  assert.equal(editor.activeTab, 'still');
  assert.equal(editor._stillTabOptIn, true);
  assert.equal(editor.tabButtons.still.hidden, false);

  ctx = 'project-b';
  serialized = JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [{ id: 'b2', frames: 72, cut: true, prompt: 'Project B fallback prompt' }],
  });
  editor.load();
  assert.equal(editor._stillTabOptIn, false, 'Project context switch clears _stillTabOptIn');
  assert.equal(editor.activeTab, 'prompt', 'renderPanel() falls back to Clip prompt tab without re-latching _stillTabOptIn');
  assert.equal(editor.tabButtons.still.hidden, true, 'Still shots tab hides after fallback');
  assert.equal(editor.promptEl.value, 'Project B fallback prompt', 'Fallback Clip tab renders on the same tick');

  // Closing Studio on Still shots tab, disconnecting still_image, and reopening falls back instead of re-latching
  host.setStillImage(true);
  const studio = new Studio();
  studio.open(host);
  editor.setTab('still');
  assert.equal(editor.activeTab, 'still');
  studio.close();

  host.setStillImage(false);
  studio.open(host);
  assert.equal(editor._stillTabOptIn, false, 'restoreSnapshot() does not re-latch _stillTabOptIn');
  assert.equal(editor.activeTab, 'prompt', 'Reopening after still_image disconnect falls back to Clip prompt tab');
  assert.equal(editor.tabButtons.still.hidden, true, 'Still shots tab hides on reopen when still_image is disconnected');
});

test('Round-2 Item 3: Studio.open() stops re-fetching text AI settings once host.aiSettingsChecked() is true, and TimelineHost defines it', async () => {
  setupDom();
  let fetchCount = 0;
  let checked = false;
  const { host } = makeStarterHost();
  host.aiSettingsChecked = () => checked;
  host.refreshTextAiStatus = () => {
    fetchCount += 1;
    checked = true;
    return Promise.resolve(false);
  };
  const studio = new Studio();
  studio.open(host);
  assert.equal(fetchCount, 1, 'First Studio.open() probes text AI settings when unchecked');
  studio.close();
  studio.open(host);
  assert.equal(fetchCount, 1, 'Subsequent Studio.open() does not re-fetch once aiSettingsChecked() is true');

  const fs = await import('node:fs');
  const path = await import('node:path');
  const timelineJs = fs.readFileSync(path.resolve(import.meta.dirname, '../../web/h3c_timeline.js'), 'utf8');
  assert.match(
    timelineJs,
    /\n  aiSettingsChecked\(\)\s*\{\s*return Boolean\(this\._aiSettingsChecked\);\s*\}/,
    'TimelineHost defines aiSettingsChecked()',
  );
});

test('Round-2 Item 4: single-item promotion while + Tools menu is open moves focus to next visible menuitem', () => {
  setupDom();
  const { host } = makeStarterHost();
  const studio = new Studio();
  studio.open(host);

  studio.openToolsMenu();
  studio.toolsMenuItems.story.focus();
  assert.equal(document.activeElement, studio.toolsMenuItems.story);

  // Promote only Story while Cast and References remain in + Tools
  host.setTextGenerator(true);
  studio.refresh();
  assert.equal(studio.toolsMenuWrap.hidden, false, '+ Tools remains visible while Cast and References are unpromoted');
  assert.equal(studio.toolsMenuItems.story.hidden, true, 'Promoted Story item hides from + Tools');
  assert.equal(document.activeElement, studio.toolsMenuItems.cast, 'Focus moves from newly hidden item to first remaining visible menuitem');
  assert.equal(studio.toolsMenuItems.cast.tabIndex, 0, 'Roving tabIndex updates on newly focused menuitem via bindMenuPopover');
  assert.equal(studio.toolsMenuItems.story.tabIndex, -1, 'Hidden promoted item tabIndex resets to -1');
});

test('Round-3: #h3cx-tools-menu is portaled onto Studio root, positioned from trigger rect, and preserves outside-click & focus checks', () => {
  setupDom();
  const { host } = makeStarterHost();
  const studio = new Studio();
  studio.open(host);

  assert.equal(studio.toolsMenu.parentNode, studio.root, '#h3cx-tools-menu must be mounted directly on Studio root');
  assert.equal(studio.bar.contains(studio.toolsMenu), false, '#h3cx-tools-menu must not live inside .h3cx-bar');
  assert.equal(studio.toolsMenuWrap.contains(studio.toolsMenu), false, '#h3cx-tools-menu must not live inside .h3cx-tools-wrap');

  // Position relative to Studio root and clamp inside narrow tablet width (760px)
  studio.root.getBoundingClientRect = () => ({ left: 20, top: 10, width: 760, height: 900, right: 780, bottom: 910 });
  studio.toolsMenuButton.getBoundingClientRect = () => ({ left: 640, top: 18, width: 80, height: 28, right: 720, bottom: 46 });
  studio.toolsMenu.getBoundingClientRect = () => ({ left: 0, top: 0, width: 220, height: 150, right: 220, bottom: 150 });

  studio.openToolsMenu();
  assert.equal(studio.toolsMenu.hidden, false);
  // Clamped left: min(640 - 20 = 620, 760 - 220 - 8 = 532) = 532px; top: 46 - 10 + 6 = 42px
  assert.equal(studio.toolsMenu.style.left, '532px', 'Popover left clamps within Studio root width');
  assert.equal(studio.toolsMenu.style.top, '42px', 'Popover top aligns 6px below trigger relative to Studio root');

  // Outside-click handler keeps menu open for clicks on portaled menu or trigger, closes on outside click
  studio._onToolsMenuOutside({ target: studio.toolsMenuItems.cast });
  assert.equal(studio.toolsMenu.hidden, false, 'Clicking inside portaled menu keeps it open');
  studio._onToolsMenuOutside({ target: studio.toolsMenuButton });
  assert.equal(studio.toolsMenu.hidden, false, 'Clicking trigger does not prematurely close via outside handler');
  studio._onToolsMenuOutside({ target: studio.root });
  assert.equal(studio.toolsMenu.hidden, true, 'Clicking outside both trigger and portaled menu closes it');

  // Focus inside portaled menu transfers to visible tab when all items promote and + Tools hides
  studio.openToolsMenu();
  studio.toolsMenuItems.assets.focus();
  assert.equal(document.activeElement, studio.toolsMenuItems.assets);
  host.setTextGenerator(true);
  host.setStillImage(true);
  host.setConnected({ images: [{ name: 'image1', title: 'Hero', file: 'hero.png' }], audios: [], videos: [], video_audios: [] });
  studio.refresh();
  assert.equal(studio.toolsMenuWrap.hidden, true);
  assert.equal(studio.toolsMenu.hidden, true);
  assert.equal(document.activeElement, studio.pageButtons.viewer, 'Focus inside portaled menu transfers to visible Viewer tab when + Tools hides');
});



